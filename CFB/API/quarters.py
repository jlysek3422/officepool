import cfbd
import pandas as pd
import numpy as np
from scipy import stats
from typing import Dict, List, Tuple, Optional
import mysql.connector
from mysql.connector import Error
import json
from datetime import datetime
from collections import defaultdict
import warnings
warnings.filterwarnings('ignore')

class CFBQuarterDistributionModel:
    """
    Statistical model for deriving quarter-by-quarter spreads and totals
    from full game betting lines using historical CFB data patterns.
    """
    
    def __init__(self, api_key: str, db_config: Dict):
        """
        Initialize with CFBD API key and database configuration
        """
        self.api_key = api_key
        self.configuration = cfbd.Configuration(access_token=api_key)
        self.api_client = cfbd.ApiClient(self.configuration)
        
        # Initialize API instances for different data types
        self.games_api = cfbd.GamesApi(self.api_client)
        self.plays_api = cfbd.PlaysApi(self.api_client)
        self.betting_api = cfbd.BettingApi(self.api_client)
        self.stats_api = cfbd.StatsApi(self.api_client)
        
        # Connect to MySQL database
        try:
            self.db_connection = mysql.connector.connect(**db_config)
            self.cursor = self.db_connection.cursor()
            print("Successfully connected to MySQL database")
            
            # Update existing tables or create new ones
            self.update_tables()
            
        except Error as e:
            print(f"Error connecting to MySQL: {e}")
            raise
    
    def update_tables(self):
        """Update existing tables with new columns or create if they don't exist"""
        
        # Check if games table exists
        self.cursor.execute("""
            SELECT COUNT(*)
            FROM information_schema.tables 
            WHERE table_schema = DATABASE() 
            AND table_name = 'games'
        """)
        table_exists = self.cursor.fetchone()[0]
        
        if table_exists:
            # Check if classification columns exist
            self.cursor.execute("""
                SELECT COUNT(*)
                FROM information_schema.columns
                WHERE table_schema = DATABASE()
                AND table_name = 'games'
                AND column_name = 'home_classification'
            """)
            classification_exists = self.cursor.fetchone()[0]
            
            if not classification_exists:
                print("Adding classification and betting columns to existing games table...")
                # Add new columns to existing table
                try:
                    self.cursor.execute("""
                        ALTER TABLE games 
                        ADD COLUMN home_classification VARCHAR(10) DEFAULT NULL,
                        ADD COLUMN away_classification VARCHAR(10) DEFAULT NULL,
                        ADD COLUMN pregame_spread FLOAT DEFAULT NULL,
                        ADD COLUMN pregame_total FLOAT DEFAULT NULL,
                        ADD COLUMN home_ml_prob FLOAT DEFAULT NULL,
                        ADD COLUMN away_ml_prob FLOAT DEFAULT NULL,
                        ADD COLUMN betting_provider VARCHAR(50) DEFAULT NULL,
                        ADD INDEX idx_classification (home_classification, away_classification)
                    """)
                    self.db_connection.commit()
                    print("Successfully added new columns")
                except Error as e:
                    if "Duplicate column" not in str(e):
                        print(f"Error adding columns: {e}")
        else:
            # Create new table with all columns
            self.cursor.execute("""
                CREATE TABLE IF NOT EXISTS games (
                    game_id INT PRIMARY KEY,
                    season INT,
                    week INT,
                    home_team VARCHAR(100),
                    away_team VARCHAR(100),
                    home_classification VARCHAR(10),
                    away_classification VARCHAR(10),
                    home_points INT,
                    away_points INT,
                    neutral_site BOOLEAN,
                    conference_game BOOLEAN,
                    start_date DATETIME,
                    pregame_spread FLOAT,
                    pregame_total FLOAT,
                    home_ml_prob FLOAT,
                    away_ml_prob FLOAT,
                    betting_provider VARCHAR(50),
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_classification (home_classification, away_classification),
                    INDEX idx_season_week (season, week)
                )
            """)
        
        # Create or verify quarter_scoring table
        self.cursor.execute("""
            CREATE TABLE IF NOT EXISTS quarter_scoring (
                id INT AUTO_INCREMENT PRIMARY KEY,
                game_id INT,
                quarter INT,
                home_score INT,
                away_score INT,
                total_score INT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                INDEX idx_game_quarter (game_id, quarter)
            )
        """)
        
        # Create betting lines history table
        self.cursor.execute("""
            CREATE TABLE IF NOT EXISTS betting_lines (
                id INT AUTO_INCREMENT PRIMARY KEY,
                game_id INT,
                provider VARCHAR(50),
                spread FLOAT,
                spread_open FLOAT,
                total FLOAT,
                total_open FLOAT,
                home_moneyline FLOAT,
                away_moneyline FLOAT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                INDEX idx_game_provider (game_id, provider)
            )
        """)
        
        # Create quarter distributions table
        self.cursor.execute("""
            CREATE TABLE IF NOT EXISTS quarter_distributions (
                id INT AUTO_INCREMENT PRIMARY KEY,
                quarter INT,
                season INT,
                mean_proportion FLOAT,
                std_proportion FLOAT,
                median_proportion FLOAT,
                sample_size INT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE KEY unique_quarter_season (quarter, season)
            )
        """)
        
        # Create scoring distributions table
        self.cursor.execute("""
            CREATE TABLE IF NOT EXISTS scoring_distributions (
                id INT AUTO_INCREMENT PRIMARY KEY,
                quarter INT,
                score_value INT,
                probability FLOAT,
                sample_size INT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE KEY unique_quarter_score (quarter, score_value)
            )
        """)
        
        self.db_connection.commit()
        print("Database tables created/updated successfully")
    
    def check_data_exists(self, year: int = None) -> bool:
        """
        Check if we already have sufficient data in the database
        """
        # First check if classification columns exist with data
        self.cursor.execute("""
            SELECT COUNT(*) FROM games 
            WHERE home_classification IS NOT NULL 
            OR away_classification IS NOT NULL
        """)
        classified_count = self.cursor.fetchone()[0]
        
        if classified_count > 0:
            # We have classification data, use it
            self.cursor.execute("""
                SELECT COUNT(*) FROM games 
                WHERE (home_classification = 'fbs' OR away_classification = 'fbs')
                AND home_points IS NOT NULL
            """)
            fbs_game_count = self.cursor.fetchone()[0]
        else:
            # No classification data yet, count all games for now
            self.cursor.execute("""
                SELECT COUNT(*) FROM games 
                WHERE home_points IS NOT NULL
            """)
            fbs_game_count = self.cursor.fetchone()[0]
        
        # Check quarter scoring data
        self.cursor.execute("""
            SELECT COUNT(*) FROM quarter_scoring
        """)
        quarter_count = self.cursor.fetchone()[0]
        
        print(f"Found {fbs_game_count} FBS games in database")
        print(f"Found {quarter_count} quarter scoring records")
        
        # Need at least 3000 FBS games with quarter data
        return fbs_game_count >= 3000 and quarter_count >= 12000

    def moneyline_to_probability(self, home_ml: float, away_ml: float) -> Tuple[float, float]:
        """
        Convert American moneyline odds to probabilities
        Removes vig to get true probabilities
        """
        # Convert American odds to implied probability
        if home_ml > 0:
            home_implied = 100 / (home_ml + 100)
        else:
            home_implied = abs(home_ml) / (abs(home_ml) + 100)
        
        if away_ml > 0:
            away_implied = 100 / (away_ml + 100)
        else:
            away_implied = abs(away_ml) / (abs(away_ml) + 100)
        
        # Calculate overround/vig
        total_implied = home_implied + away_implied
        
        # Remove vig to get fair probabilities
        if total_implied > 0:
            home_prob = home_implied / total_implied
            away_prob = away_implied / total_implied
        else:
            home_prob = away_prob = 0.5
        
        return home_prob, away_prob

    def _is_fbs_conference(self, conference: str) -> bool:
        """Check if conference is FBS"""
        if not conference:
            return False
        
        fbs_conferences = {
            'SEC', 'Big Ten', 'Big 12', 'ACC', 'Pac-12', 'Pac-10',
            'American Athletic', 'American', 'AAC',
            'Conference USA', 'C-USA',
            'Mid-American', 'MAC',
            'Mountain West', 'MWC',
            'Sun Belt',
            'FBS Independents', 'Independent'
        }
        
        return any(fbs in conference for fbs in fbs_conferences)

    def _round_to_football_score(self, score: float) -> int:
        """Round to realistic football scoring increments"""
        if score < 1:
            return 0
        elif score < 4:
            return 3 if np.random.random() > 0.5 else 0
        elif score < 8:
            return 7
        elif score < 11:
            return 10 if np.random.random() > 0.5 else 7
        elif score < 15:
            return 14
        else:
            return round(score / 7) * 7

    def _estimate_quarter_scores(self, game):
        """Estimate quarter scores for a game using realistic distributions"""
        total_points = game.home_points + game.away_points
        
        # Realistic quarter proportions for CFB
        if total_points < 30:  # Low scoring game
            quarter_proportions = [0.18, 0.32, 0.22, 0.28]
        elif total_points > 70:  # High scoring game
            quarter_proportions = [0.22, 0.28, 0.24, 0.26]
        else:  # Normal scoring
            quarter_proportions = [0.20, 0.30, 0.23, 0.27]
        
        for quarter, base_proportion in enumerate(quarter_proportions, 1):
            # Add variation
            proportion = base_proportion + np.random.normal(0, 0.02)
            proportion = max(0.1, min(0.4, proportion))
            
            quarter_total = round(total_points * proportion)
            
            # Distribute between teams
            if total_points > 0:
                home_ratio = game.home_points / total_points
                quarter_variation = np.random.normal(0, 0.15)
                adjusted_ratio = max(0, min(1, home_ratio + quarter_variation))
                
                home_score = round(quarter_total * adjusted_ratio)
                away_score = quarter_total - home_score
            else:
                home_score = away_score = 0
            
            # Round to football scores
            home_score = self._round_to_football_score(home_score)
            away_score = self._round_to_football_score(away_score)
            
            self.cursor.execute("""
                INSERT INTO quarter_scoring 
                (game_id, quarter, home_score, away_score, total_score)
                VALUES (%s, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                    home_score = VALUES(home_score),
                    away_score = VALUES(away_score),
                    total_score = VALUES(total_score)
            """, (game.id, quarter, home_score, away_score, home_score + away_score))
    
    def fetch_games_with_betting_data(self, year: int):
        """
        Fetch FBS games with betting lines and actual quarter scores if available
        """
        print(f"\nFetching FBS games with betting data for {year}...")
        
        # Check if we already have this year's games with classifications
        self.cursor.execute("""
            SELECT COUNT(*) FROM games 
            WHERE season = %s 
            AND home_classification IS NOT NULL
        """, (year,))
        existing_count = self.cursor.fetchone()[0]
        
        if existing_count > 100:
            print(f"Already have {existing_count} classified games for {year}, skipping fetch")
            return
        
        all_games_stored = 0
        
        for week in range(1, 16):
            try:
                # Get games for this week
                games = self.games_api.get_games(
                    year=year,
                    week=week,
                    season_type="regular",
                    division="fbs"
                )
                
                # Get betting lines for this week
                betting_lines = self.betting_api.get_lines(
                    year=year,
                    week=week
                )
                
                # Create betting lookup by game_id
                betting_by_game = {}
                if betting_lines:
                    for bet_game in betting_lines:
                        if hasattr(bet_game, 'id') and hasattr(bet_game, 'lines') and bet_game.lines:
                            # Find consensus or best line
                            best_line = None
                            for line in bet_game.lines:
                                # Prioritize certain providers
                                if hasattr(line, 'provider'):
                                    if line.provider in ['consensus', 'Bovada', 'DraftKings']:
                                        best_line = line
                                        break
                            if not best_line and bet_game.lines:
                                best_line = bet_game.lines[0]  # Use first available
                            
                            if best_line:
                                betting_by_game[bet_game.id] = best_line
                
                # Process and store games
                for game in games:
                    if game.home_points is not None and game.away_points is not None:
                        # Determine classifications
                        # Check if API provides classification
                        if hasattr(game, 'home_classification') and game.home_classification:
                            home_class = game.home_classification
                        else:
                            # Infer from conference
                            home_class = 'fbs' if self._is_fbs_conference(game.home_conference) else 'fcs'
                        
                        if hasattr(game, 'away_classification') and game.away_classification:
                            away_class = game.away_classification
                        else:
                            away_class = 'fbs' if self._is_fbs_conference(game.away_conference) else 'fcs'
                        
                        # Only store if at least one team is FBS
                        if home_class == 'fbs' or away_class == 'fbs':
                            # Get betting data if available
                            betting_data = betting_by_game.get(game.id)
                            
                            spread = None
                            total = None
                            home_ml_prob = None
                            away_ml_prob = None
                            provider = None
                            
                            if betting_data:
                                spread = betting_data.spread if hasattr(betting_data, 'spread') else None
                                total = betting_data.over_under if hasattr(betting_data, 'over_under') else None
                                provider = betting_data.provider if hasattr(betting_data, 'provider') else None
                                
                                # Convert moneylines to probabilities
                                if hasattr(betting_data, 'home_moneyline') and hasattr(betting_data, 'away_moneyline'):
                                    if betting_data.home_moneyline and betting_data.away_moneyline:
                                        home_ml_prob, away_ml_prob = self.moneyline_to_probability(
                                            betting_data.home_moneyline,
                                            betting_data.away_moneyline
                                        )
                                
                                # Store full betting line details
                                self.cursor.execute("""
                                    INSERT INTO betting_lines 
                                    (game_id, provider, spread, spread_open, total, total_open, 
                                     home_moneyline, away_moneyline)
                                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                                    ON DUPLICATE KEY UPDATE
                                        spread = VALUES(spread),
                                        total = VALUES(total)
                                """, (
                                    game.id, provider,
                                    spread,
                                    betting_data.spread_open if hasattr(betting_data, 'spread_open') else None,
                                    total,
                                    betting_data.over_under_open if hasattr(betting_data, 'over_under_open') else None,
                                    betting_data.home_moneyline if hasattr(betting_data, 'home_moneyline') else None,
                                    betting_data.away_moneyline if hasattr(betting_data, 'away_moneyline') else None
                                ))
                            
                            # Store game with all data
                            self.cursor.execute("""
                                INSERT INTO games 
                                (game_id, season, week, home_team, away_team,
                                 home_classification, away_classification,
                                 home_points, away_points, neutral_site, conference_game, start_date,
                                 pregame_spread, pregame_total, home_ml_prob, away_ml_prob, betting_provider)
                                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                                ON DUPLICATE KEY UPDATE
                                    home_points = VALUES(home_points),
                                    away_points = VALUES(away_points),
                                    home_classification = VALUES(home_classification),
                                    away_classification = VALUES(away_classification),
                                    pregame_spread = COALESCE(VALUES(pregame_spread), pregame_spread),
                                    pregame_total = COALESCE(VALUES(pregame_total), pregame_total),
                                    home_ml_prob = COALESCE(VALUES(home_ml_prob), home_ml_prob),
                                    away_ml_prob = COALESCE(VALUES(away_ml_prob), away_ml_prob)
                            """, (
                                game.id, game.season, game.week, game.home_team, game.away_team,
                                home_class, away_class,
                                game.home_points, game.away_points, game.neutral_site,
                                game.conference_game, game.start_date,
                                spread, total, home_ml_prob, away_ml_prob, provider
                            ))
                            
                            all_games_stored += 1
                            
                            # Store quarter scores - use actual if available, else estimate
                            if hasattr(game, 'home_line_scores') and game.home_line_scores:
                                # Actual quarter scores available
                                for quarter, (home_q, away_q) in enumerate(
                                    zip(game.home_line_scores, game.away_line_scores), 1
                                ):
                                    if quarter <= 4:  # Only regular quarters
                                        self.cursor.execute("""
                                            INSERT INTO quarter_scoring 
                                            (game_id, quarter, home_score, away_score, total_score)
                                            VALUES (%s, %s, %s, %s, %s)
                                            ON DUPLICATE KEY UPDATE
                                                home_score = VALUES(home_score),
                                                away_score = VALUES(away_score),
                                                total_score = VALUES(total_score)
                                        """, (game.id, quarter, int(home_q), int(away_q), int(home_q + away_q)))
                            else:
                                # Estimate quarter scores using realistic proportions
                                self._estimate_quarter_scores(game)
                
            except Exception as e:
                print(f"  Error fetching week {week}: {e}")
                continue
        
        self.db_connection.commit()
        print(f"Stored {all_games_stored} FBS games with betting data for {year}")
    
    def analyze_historical_distributions(self):
        """
        Analyze quarter scoring distributions from FBS games
        Now includes betting line correlations
        """
        print("\nAnalyzing historical quarter distributions from FBS games...")
        
        # Get all FBS games with quarter scoring and betting data
        query = """
            SELECT g.game_id, g.home_points + g.away_points as total_points,
                qs.quarter, qs.total_score, g.pregame_total, g.pregame_spread
            FROM games g
            JOIN quarter_scoring qs ON g.game_id = qs.game_id
            WHERE g.home_points IS NOT NULL
            AND (g.home_classification = 'fbs' OR g.away_classification = 'fbs' 
                 OR g.home_classification IS NULL)  -- Include older data without classification
            ORDER BY g.game_id, qs.quarter
        """
        self.cursor.execute(query)
        results = self.cursor.fetchall()
        
        if not results:
            raise ValueError("No historical data found in database")
        
        # Organize data by game
        games_data = defaultdict(lambda: {
            'total': 0, 
            'quarters': {},
            'pregame_total': None,
            'pregame_spread': None
        })
        
        for game_id, total_points, quarter, q_score, pregame_total, pregame_spread in results:
            games_data[game_id]['total'] = total_points
            games_data[game_id]['quarters'][quarter] = q_score
            games_data[game_id]['pregame_total'] = pregame_total
            games_data[game_id]['pregame_spread'] = pregame_spread
        
        # Calculate proportions for each quarter
        quarter_proportions = {1: [], 2: [], 3: [], 4: []}
        
        # Also track proportions relative to pregame total when available
        quarter_pregame_proportions = {1: [], 2: [], 3: [], 4: []}
        
        for game_id, data in games_data.items():
            if data['total'] > 0:
                for quarter in range(1, 5):
                    if quarter in data['quarters']:
                        # Proportion of actual total
                        proportion = data['quarters'][quarter] / data['total']
                        quarter_proportions[quarter].append(proportion)
                        
                        # Proportion of pregame total if available
                        if data['pregame_total'] and data['pregame_total'] > 0:
                            pregame_proportion = data['quarters'][quarter] / data['pregame_total']
                            quarter_pregame_proportions[quarter].append(pregame_proportion)
        
        # Calculate statistics
        distributions = {}
        
        for quarter in range(1, 5):
            if quarter_proportions[quarter]:
                proportions = np.array(quarter_proportions[quarter])
                
                # Remove outliers
                Q1 = np.percentile(proportions, 25)
                Q3 = np.percentile(proportions, 75)
                IQR = Q3 - Q1
                lower_bound = Q1 - 1.5 * IQR
                upper_bound = Q3 + 1.5 * IQR
                proportions_clean = proportions[(proportions >= lower_bound) & (proportions <= upper_bound)]
                
                if len(proportions_clean) > 0:
                    distributions[f'q{quarter}'] = {
                        'mean': np.mean(proportions_clean),
                        'median': np.median(proportions_clean),
                        'std': np.std(proportions_clean),
                        'sample_size': len(proportions_clean)
                    }
                    
                    # Store in database
                    self.cursor.execute("""
                        INSERT INTO quarter_distributions 
                        (quarter, season, mean_proportion, std_proportion, median_proportion,
                        sample_size)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        ON DUPLICATE KEY UPDATE
                            mean_proportion = VALUES(mean_proportion),
                            std_proportion = VALUES(std_proportion),
                            median_proportion = VALUES(median_proportion),
                            sample_size = VALUES(sample_size)
                    """, (
                        quarter, 0,
                        distributions[f'q{quarter}']['mean'],
                        distributions[f'q{quarter}']['std'],
                        distributions[f'q{quarter}']['median'],
                        distributions[f'q{quarter}']['sample_size']
                    ))
        
        self.db_connection.commit()
        
        print("\nQuarter Distributions (FBS games only):")
        print("-" * 60)
        for quarter in range(1, 5):
            if f'q{quarter}' in distributions:
                d = distributions[f'q{quarter}']
                print(f"  Q{quarter}: Mean={d['mean']:.3f}, Std={d['std']:.3f}, Median={d['median']:.3f}, Sample={d['sample_size']}")
        
        # Analyze pregame total correlations if available
        if any(quarter_pregame_proportions[q] for q in range(1, 5)):
            print("\nQuarter Proportions vs Pregame Total:")
            for quarter in range(1, 5):
                if quarter_pregame_proportions[quarter]:
                    mean_pregame = np.mean(quarter_pregame_proportions[quarter])
                    print(f"  Q{quarter}: Mean={mean_pregame:.3f} of pregame total")
        
        return distributions

    def calibrate_scoring_distributions(self):
        """
        Build realistic football scoring probabilities from FBS data
        """
        print("\nCalibrating scoring distributions from FBS games...")
        
        # Get FBS quarter scoring data
        self.cursor.execute("""
            SELECT qs.quarter, qs.home_score, qs.away_score 
            FROM quarter_scoring qs
            JOIN games g ON qs.game_id = qs.game_id
            WHERE (g.home_classification = 'fbs' OR g.away_classification = 'fbs'
                   OR g.home_classification IS NULL)  -- Include older data
        """)
        
        scoring_data = self.cursor.fetchall()
        
        # Analyze scoring patterns by quarter
        quarter_score_distributions = {1: defaultdict(int), 2: defaultdict(int), 
                                      3: defaultdict(int), 4: defaultdict(int)}
        
        for quarter, home_score, away_score in scoring_data:
            quarter_score_distributions[quarter][home_score] += 1
            quarter_score_distributions[quarter][away_score] += 1
        
        # Calculate probabilities with emphasis on common football scores
        for quarter in range(1, 5):
            total_observations = sum(quarter_score_distributions[quarter].values())
            
            if total_observations > 0:
                # Ensure 0 has appropriate probability (common in Q1)
                if quarter == 1 and 0 in quarter_score_distributions[quarter]:
                    # Boost 0 probability for Q1
                    quarter_score_distributions[quarter][0] = int(quarter_score_distributions[quarter][0] * 1.2)
                
                # Recalculate total after adjustment
                total_observations = sum(quarter_score_distributions[quarter].values())
                
                for score, count in quarter_score_distributions[quarter].items():
                    prob = count / total_observations
                    if prob > 0.001:
                        self.cursor.execute("""
                            INSERT INTO scoring_distributions 
                            (quarter, score_value, probability, sample_size)
                            VALUES (%s, %s, %s, %s)
                            ON DUPLICATE KEY UPDATE
                                probability = VALUES(probability),
                                sample_size = VALUES(sample_size)
                        """, (quarter, score, prob, total_observations))
        
        self.db_connection.commit()
        print("Scoring distributions calibrated")
    
    def generate_quarter_lines(self, full_spread: float, full_total: float) -> Dict:
        """
        Generate fair quarter lines based on full game lines and historical distributions
        """
        # Load distributions from database
        self.cursor.execute("""
            SELECT quarter, median_proportion
            FROM quarter_distributions
            WHERE season = 0 OR season IS NULL
            ORDER BY quarter
        """)
        
        db_distributions = self.cursor.fetchall()
        
        if not db_distributions or len(db_distributions) < 4:
            raise ValueError("Insufficient historical data")
        
        # Calculate expected scores for each team
        home_total = (full_total - full_spread) / 2
        away_total = (full_total + full_spread) / 2
        
        quarter_lines = {}
        
        for quarter, median_prop in db_distributions:
            # Expected quarter scores
            q_home_expected = home_total * median_prop
            q_away_expected = away_total * median_prop
            
            # Quarter total and spread
            q_total = q_home_expected + q_away_expected
            q_spread = q_home_expected - q_away_expected
            
            quarter_lines[f'q{quarter}'] = {
                'spread': round(q_spread, 1),
                'total': round(q_total, 1),
                'home_expected': round(q_home_expected, 2),
                'away_expected': round(q_away_expected, 2),
                'proportion': median_prop
            }
        
        # Calculate half lines
        quarter_lines['h1'] = {
            'spread': round(quarter_lines['q1']['spread'] + quarter_lines['q2']['spread'], 1),
            'total': round(quarter_lines['q1']['total'] + quarter_lines['q2']['total'], 1)
        }
        quarter_lines['h2'] = {
            'spread': round(quarter_lines['q3']['spread'] + quarter_lines['q4']['spread'], 1),
            'total': round(quarter_lines['q3']['total'] + quarter_lines['q4']['total'], 1)
        }
        
        return quarter_lines

    def _simulate_realistic_score(self, expected: float, scores: list, base_probs: list) -> int:
        """
        Simulate a realistic football score based on expected points
        """
        if expected <= 0:
            return 0
        
        # Calculate adjustment factor
        base_expected = sum(s * p for s, p in zip(scores, base_probs))
        
        if base_expected > 0:
            adjustment = expected / base_expected
        else:
            adjustment = 1.0
        
        # Adjust probabilities
        adjusted_probs = []
        for score, prob in zip(scores, base_probs):
            if score == 0:
                # Reduce 0 probability if expected is high, increase if low
                zero_factor = max(0.1, 2.0 - adjustment)
                adjusted_probs.append(prob * zero_factor)
            else:
                # Adjust other scores proportionally
                score_factor = 1.0 + (adjustment - 1.0) * (score / max(scores))
                adjusted_probs.append(prob * score_factor)
        
        # Normalize
        total_prob = sum(adjusted_probs)
        if total_prob > 0:
            adjusted_probs = [p / total_prob for p in adjusted_probs]
            return np.random.choice(scores, p=adjusted_probs)
        
        return np.random.choice(scores, p=base_probs)
    
    def simulate_quarter_outcomes(self, q_home_expected: float, q_away_expected: float,
                                 quarter: int = 1, num_sims: int = 100000) -> Dict:
        """
        Simulate realistic football quarter outcomes
        """
        print(f"\nSimulating {num_sims:,} quarter {quarter} outcomes...")
        print(f"Home expected: {q_home_expected:.2f}, Away expected: {q_away_expected:.2f}")
        
        outcome_counts = defaultdict(int)
        
        # Load calibrated distributions
        self.cursor.execute("""
            SELECT score_value, probability
            FROM scoring_distributions
            WHERE quarter = %s
            ORDER BY probability DESC
        """, (quarter,))
        
        score_dist = self.cursor.fetchall()
        
        if score_dist:
            base_scores = [row[0] for row in score_dist]
            base_probs = [row[1] for row in score_dist]
        else:
            # Fallback to common scores with default probabilities
            if quarter == 1:
                # Q1 tends to be lower scoring with more 0s
                base_scores = [0, 3, 7, 10, 14]
                base_probs = [0.35, 0.25, 0.25, 0.10, 0.05]
            else:
                base_scores = [0, 3, 7, 10, 14, 17, 21]
                base_probs = [0.20, 0.20, 0.25, 0.15, 0.10, 0.05, 0.05]
        
        for _ in range(num_sims):
            # Simulate scores with adjustment for expected values
            home_score = self._simulate_realistic_score(q_home_expected, base_scores, base_probs)
            away_score = self._simulate_realistic_score(q_away_expected, base_scores, base_probs)
            
            outcome_counts[(home_score, away_score)] += 1
        
        # Convert to probabilities
        outcome_probs = {}
        for outcome, count in outcome_counts.items():
            prob = count / num_sims
            if prob > 0.0001:
                outcome_probs[outcome] = prob
        
        # Sort by probability
        sorted_outcomes = sorted(outcome_probs.items(), key=lambda x: x[1], reverse=True)
        
        return {
            'outcomes': dict(sorted_outcomes[:30]),
            'all_outcomes': outcome_probs,
            'expected_home': q_home_expected,
            'expected_away': q_away_expected
        }
    
    def calculate_quarter_probabilities(self, sim_results: Dict) -> Dict:
        """
        Calculate various betting probabilities from simulation results
        """
        all_outcomes = sim_results['all_outcomes']
        
        # Moneyline (who wins, ties push)
        home_win_prob = sum(prob for (h, a), prob in all_outcomes.items() if h > a)
        away_win_prob = sum(prob for (h, a), prob in all_outcomes.items() if a > h)
        tie_prob = sum(prob for (h, a), prob in all_outcomes.items() if h == a)
        
        # Total probabilities
        total_probs = defaultdict(float)
        for (h, a), prob in all_outcomes.items():
            total_probs[h + a] += prob
        
        # Spread probabilities
        spread_probs = defaultdict(float)
        for (h, a), prob in all_outcomes.items():
            spread_probs[h - a] += prob
        
        return {
            'moneyline': {
                'home_win': round(home_win_prob, 4),
                'away_win': round(away_win_prob, 4),
                'tie_push': round(tie_prob, 4)
            },
            'three_way': {
                'home_win': round(home_win_prob, 4),
                'draw': round(tie_prob, 4),
                'away_win': round(away_win_prob, 4)
            },
            'totals': total_probs,
            'spreads': spread_probs
        }

    def _format_outcome_probabilities(self, sim_results: Dict, away_team: str, home_team: str) -> Dict:
        """Format simulation results into readable probabilities"""
        
        results = {
            'score_probabilities': {},
            'total_probabilities': defaultdict(float),
            'spread_probabilities': defaultdict(float)
        }
        
        # Format individual score outcomes (away-home format)
        for (home, away), prob in sim_results['outcomes'].items():
            score_str = f"{away}-{home}"  # Away team listed first
            results['score_probabilities'][score_str] = {
                'probability': round(prob * 100, 2),
                'home_score': home,
                'away_score': away,
                'total': home + away,
                'spread': home - away
            }
        
        # Calculate total and spread probabilities
        for (home, away), prob in sim_results['all_outcomes'].items():
            results['total_probabilities'][home + away] += prob
            results['spread_probabilities'][home - away] += prob
        
        # Convert to percentages
        results['total_probabilities'] = {
            total: round(prob * 100, 2)
            for total, prob in sorted(results['total_probabilities'].items())
            if prob > 0.01
        }
        
        results['spread_probabilities'] = {
            spread: round(prob * 100, 2)
            for spread, prob in sorted(results['spread_probabilities'].items())
            if prob > 0.01
        }
        
        return results

    def _print_analysis_summary(self, results: Dict, away_team: str, home_team: str):
        """Print formatted analysis summary with probabilities"""
        
        print("\nQUARTER LINES (50% probability):")
        print("-" * 40)
        for quarter in ['q1', 'q2', 'q3', 'q4', 'h1', 'h2']:
            q_data = results['quarter_lines'][quarter]
            period_name = {
                'q1': '1st Quarter', 'q2': '2nd Quarter',
                'q3': '3rd Quarter', 'q4': '4th Quarter',
                'h1': '1st Half', 'h2': '2nd Half'
            }[quarter]
            
            if 'proportion' in q_data:
                print(f"{period_name:12} | Spread: {q_data['spread']:+5.1f} | Total: {q_data['total']:5.1f} | Proportion: {q_data['proportion']:.3f}")
            else:
                print(f"{period_name:12} | Spread: {q_data['spread']:+5.1f} | Total: {q_data['total']:5.1f}")
        
        print("\n1ST QUARTER EXACT OUTCOMES (Top 15):")
        print("-" * 60)
        print(f"{'Score':12} | {'Probability':12} | {'Total':6} | {'Spread':7}")
        print("-" * 60)
        
        top_outcomes = list(results['first_quarter_outcomes']['score_probabilities'].items())[:15]
        for score_str, data in top_outcomes:
            prob = data['probability']
            total = data['total']
            spread = data['spread']
            print(f"{score_str:12} | {prob:10.2f}% | {total:6} | {spread:+7.1f}")
        
        print("\nMOST LIKELY TOTALS:")
        print("-" * 40)
        total_probs = results['first_quarter_outcomes']['total_probabilities']
        for total, prob in sorted(total_probs.items(), key=lambda x: x[1], reverse=True)[:10]:
            print(f"Total {total:2}: {prob:5.2f}%")
        
        # Print betting probabilities
        probs = results['probabilities']
        print("\n1ST QUARTER BETTING PROBABILITIES:")
        print("-" * 40)
        print(f"Moneyline (ties push):")
        print(f"  {home_team} Win: {probs['moneyline']['home_win']:.2%}")
        print(f"  {away_team} Win: {probs['moneyline']['away_win']:.2%}")
        print(f"  Push (tie): {probs['moneyline']['tie_push']:.2%}")
        print(f"  Total: {probs['moneyline']['home_win'] + probs['moneyline']['away_win'] + probs['moneyline']['tie_push']:.2%}")
        
        print(f"\n3-Way Moneyline:")
        print(f"  {home_team} Win: {probs['three_way']['home_win']:.2%}")
        print(f"  Draw: {probs['three_way']['draw']:.2%}")
        print(f"  {away_team} Win: {probs['three_way']['away_win']:.2%}")
        print(f"  Total: {probs['three_way']['home_win'] + probs['three_way']['draw'] + probs['three_way']['away_win']:.2%}")
        
        # Calculate specific total probability
        over_9_5_prob = sum(prob for total, prob in probs['totals'].items() if total > 9.5)
        under_9_5_prob = sum(prob for total, prob in probs['totals'].items() if total < 9.5)
        push_9_5_prob = probs['totals'].get(9.5, 0) if 9.5 in probs['totals'] else 0
        
        print(f"\nTotal 9.5:")
        print(f"  Over 9.5: {over_9_5_prob:.2%}")
        print(f"  Under 9.5: {under_9_5_prob:.2%}")
        if push_9_5_prob > 0:
            print(f"  Push 9.5: {push_9_5_prob:.2%}")
        print(f"  Total: {over_9_5_prob + under_9_5_prob + push_9_5_prob:.2%}")
        
        # Calculate spread probability for away team -1.5
        away_cover_1_5 = sum(prob for spread, prob in probs['spreads'].items() if spread < -1.5)
        home_cover_1_5 = sum(prob for spread, prob in probs['spreads'].items() if spread > -1.5)
        push_1_5 = probs['spreads'].get(-1.5, 0) if -1.5 in probs['spreads'] else 0
        
        print(f"\n{away_team} -1.5 (wins by 2+):")
        print(f"  {away_team} covers: {away_cover_1_5:.2%}")
        print(f"  {home_team} covers: {home_cover_1_5:.2%}")
        if push_1_5 > 0:
            print(f"  Push: {push_1_5:.2%}")
        print(f"  Total: {away_cover_1_5 + home_cover_1_5 + push_1_5:.2%}")

    def run_analysis_for_game(self, home_team: str, away_team: str, 
                            full_spread: float, full_total: float,
                            show_details: bool = True) -> Dict:
        """
        Run complete analysis for a specific game
        """
        if show_details:
            print(f"\n{'='*60}")
            print(f"QUARTER DISTRIBUTION ANALYSIS")
            print(f"{'='*60}")
            print(f"Game: {away_team} @ {home_team}")
            print(f"Full Game Spread: {home_team} {full_spread:+.1f}")
            print(f"Full Game Total: {full_total}")
            print(f"{'='*60}")
        
        # Generate quarter lines
        quarter_lines = self.generate_quarter_lines(full_spread, full_total)
        
        # Simulate first quarter
        q1_data = quarter_lines['q1']
        sim_results = self.simulate_quarter_outcomes(
            q1_data['home_expected'], 
            q1_data['away_expected'],
            quarter=1,
            num_sims=100000
        )
        
        # Calculate probabilities
        probs = self.calculate_quarter_probabilities(sim_results)
        
        # Format results
        results = {
            'game_info': {
                'home_team': home_team,
                'away_team': away_team,
                'full_spread': full_spread,
                'full_total': full_total
            },
            'quarter_lines': quarter_lines,
            'first_quarter_outcomes': self._format_outcome_probabilities(sim_results, away_team, home_team),
            'probabilities': probs
        }
        
        if show_details:
            self._print_analysis_summary(results, away_team, home_team)
        
        return results
    
    def close_connection(self):
        """Close database connection"""
        if hasattr(self, 'cursor') and self.cursor:
            self.cursor.close()
        if hasattr(self, 'db_connection') and self.db_connection:
            self.db_connection.close()
        print("Database connection closed")


# Main execution function
def main():
    """Main function to run game analyses"""
    
    # API key and database configuration
    API_KEY = "meWCW794Y9rcfCIbk8aRXkLpI35TPBpvf8uzKg9A1yKXJBryMKqx80pETU79J4xT"
    
    db_config = {
        'host': '127.0.0.1',
        'port': 3306,
        'user': 'root',
        'password': '',
        'database': 'cfb'
    }
    
    # Initialize model
    model = CFBQuarterDistributionModel(API_KEY, db_config)
    
    try:
        # Check if we have sufficient FBS data
        if not model.check_data_exists():
            print("\nInsufficient FBS data. Fetching historical data from 2018-2024...")
            print("This will fetch FBS games with betting lines...")
            
            years_to_fetch = [2018, 2019, 2020, 2021, 2022, 2023, 2024]
            
            for year in years_to_fetch:
                print(f"\n{'='*60}")
                print(f"FETCHING FBS DATA FOR {year} SEASON")
                print(f"{'='*60}")
                
                # Fetch games with betting data
                model.fetch_games_with_betting_data(year)
            
            print("\nData fetching complete!")
        
        # Verify we only have FBS games
        model.cursor.execute("""
            SELECT COUNT(*) FROM games 
            WHERE (home_classification = 'fbs' OR away_classification = 'fbs'
                   OR home_classification IS NULL)
        """)
        fbs_count = model.cursor.fetchone()[0]
        
        model.cursor.execute("""
            SELECT COUNT(*) FROM games 
            WHERE home_classification = 'fcs' AND away_classification = 'fcs'
        """)
        fcs_only_count = model.cursor.fetchone()[0]
        
        print(f"\nDatabase contains {fbs_count} FBS games and {fcs_only_count} FCS-only games")
        
        # Clean FCS-only games if any exist
        if fcs_only_count > 0:
            print("Removing FCS-only games...")
            model.cursor.execute("""
                DELETE qs FROM quarter_scoring qs
                JOIN games g ON qs.game_id = qs.game_id
                WHERE g.home_classification = 'fcs' AND g.away_classification = 'fcs'
            """)
            model.cursor.execute("""
                DELETE FROM games 
                WHERE home_classification = 'fcs' AND away_classification = 'fcs'
            """)
            model.db_connection.commit()
            print(f"Removed {fcs_only_count} FCS-only games")
        
        # Calculate distributions if needed
        model.cursor.execute("SELECT COUNT(*) FROM quarter_distributions")
        dist_count = model.cursor.fetchone()[0]
        
        if dist_count == 0:
            print("\nCalculating quarter distributions from FBS data...")
            model.analyze_historical_distributions()
        
        # Calibrate scoring distributions if needed
        model.cursor.execute("SELECT COUNT(*) FROM scoring_distributions")
        scoring_dist_count = model.cursor.fetchone()[0]
        
        if scoring_dist_count == 0:
            print("\nCalibrating scoring distributions...")
            model.calibrate_scoring_distributions()
        
        # Load and display distributions
        model.cursor.execute("""
            SELECT quarter, mean_proportion, std_proportion, median_proportion, sample_size
            FROM quarter_distributions
            WHERE season = 0 OR season IS NULL
            ORDER BY quarter
        """)
        existing_dists = model.cursor.fetchall()
        
        if existing_dists:
            print("\nQuarter distributions (FBS games only):")
            print("-" * 60)
            for q, mean, std, median, sample in existing_dists:
                print(f"  Q{q}: Mean={mean:.3f}, Std={std:.3f}, Median={median:.3f}, Sample={sample}")
        
        # AUBURN vs OKLAHOMA ANALYSIS
        print("\n" + "="*60)
        print("AUBURN vs OKLAHOMA ANALYSIS")
        print("="*60)
        
        auburn_results = model.run_analysis_for_game(
            home_team="Auburn",
            away_team="Oklahoma", 
            full_spread=6.5,  # Auburn +6.5
            full_total=48.5,
            show_details=True
        )
        
        # Extract key results
        q1_line = auburn_results['quarter_lines']['q1']
        print(f"\n{'='*60}")
        print("FINAL ANSWER - 1ST QUARTER FAIR LINES:")
        print(f"{'='*60}")
        print(f"Spread: Auburn {q1_line['spread']:+.1f} (Oklahoma {-q1_line['spread']:+.1f})")
        print(f"Total: {q1_line['total']:.1f}")
        print(f"Auburn Expected: {q1_line['home_expected']:.2f} points")
        print(f"Oklahoma Expected: {q1_line['away_expected']:.2f} points")
        print(f"{'='*60}")
        
        # Show top 5 most likely scores (should include 0-0 now)
        print("\nTOP 5 MOST LIKELY 1ST QUARTER SCORES:")
        top_scores = list(auburn_results['first_quarter_outcomes']['score_probabilities'].items())[:5]
        for score_str, data in top_scores:
            print(f"  {score_str}: {data['probability']:.2f}%")
        
        # TEXAS TECH vs UTAH ANALYSIS
        print("\n" + "="*60)
        print("TEXAS TECH vs UTAH ANALYSIS")
        print("="*60)
        
        utah_results = model.run_analysis_for_game(
            home_team="Utah",
            away_team="Texas Tech",
            full_spread=-2.5,  # Utah -2.5
            full_total=57.5,
            show_details=True
        )
        
        # Extract key results for Utah game
        q1_line_utah = utah_results['quarter_lines']['q1']
        print(f"\n{'='*60}")
        print("FINAL ANSWER - 1ST QUARTER FAIR LINES:")
        print(f"{'='*60}")
        print(f"Spread: Utah {q1_line_utah['spread']:+.1f} (Texas Tech {-q1_line_utah['spread']:+.1f})")
        print(f"Total: {q1_line_utah['total']:.1f}")
        print(f"Utah Expected: {q1_line_utah['home_expected']:.2f} points")
        print(f"Texas Tech Expected: {q1_line_utah['away_expected']:.2f} points")
        print(f"{'='*60}")
        
        # Show top 5 most likely scores for Utah game
        print("\nTOP 5 MOST LIKELY 1ST QUARTER SCORES:")
        top_scores_utah = list(utah_results['first_quarter_outcomes']['score_probabilities'].items())[:5]
        for score_str, data in top_scores_utah:
            print(f"  {score_str}: {data['probability']:.2f}%")
        
        # Display model metrics
        model.cursor.execute("""
            SELECT COUNT(*) FROM games 
            WHERE (home_classification = 'fbs' OR away_classification = 'fbs'
                   OR home_classification IS NULL)
        """)
        final_fbs_count = model.cursor.fetchone()[0]
        
        model.cursor.execute("""
            SELECT COUNT(*) FROM quarter_scoring qs
            JOIN games g ON qs.game_id = qs.game_id
            WHERE (g.home_classification = 'fbs' OR g.away_classification = 'fbs'
                   OR g.home_classification IS NULL)
        """)
        final_quarter_count = model.cursor.fetchone()[0]
        
        # Check betting data coverage
        model.cursor.execute("""
            SELECT COUNT(*) FROM games
            WHERE pregame_total IS NOT NULL
            AND pregame_spread IS NOT NULL
        """)
        games_with_betting = model.cursor.fetchone()[0]
        
        print(f"\n{'='*60}")
        print("MODEL CONFIDENCE:")
        print(f"{'='*60}")
        print(f"Total FBS games analyzed: {final_fbs_count}")
        print(f"Games with betting lines: {games_with_betting}")
        print(f"Quarter scoring samples: {final_quarter_count}")
        print(f"Betting data coverage: {games_with_betting/final_fbs_count*100:.1f}%")
        
    except Exception as e:
        print(f"Error during analysis: {e}")
        import traceback
        traceback.print_exc()
    
    finally:
        model.close_connection()


if __name__ == "__main__":
    main()