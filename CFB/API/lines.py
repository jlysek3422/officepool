import cfbd
import mysql.connector
from mysql.connector import Error
from typing import Dict, List, Optional
from collections import defaultdict

class KickoffPlayProcessor:
    def __init__(self, api_key: str, db_config: Dict):
        # Initialize CFBD API configuration with access token
        self.configuration = cfbd.Configuration(access_token=api_key)
        self.api_client = cfbd.ApiClient(self.configuration)
        self.plays_api = cfbd.PlaysApi(self.api_client)
        self.games_api = cfbd.GamesApi(self.api_client)

        try:
            # Connect to MySQL database using provided configuration
            self.db_connection = mysql.connector.connect(**db_config)
            self.cursor = self.db_connection.cursor()
            print("Successfully connected to MySQL database.")
            self._setup_kickoff_table()
        except Error as e:
            print(f"Error connecting to MySQL database: {e}")
            raise

    def _setup_kickoff_table(self):
        """Creates the kickoff_plays table if it doesn't exist."""
        try:
            # Create table with proper schema for storing kickoff play data
            self.cursor.execute("""
                CREATE TABLE IF NOT EXISTS kickoff_plays (
                    game_id INT PRIMARY KEY,
                    year INT,
                    week INT,
                    kicking_team VARCHAR(255),
                    receiving_team VARCHAR(255)
                )
            """)
            self.db_connection.commit()
            print("Table kickoff_plays created/verified successfully.")
        except Error as e:
            print(f"Error creating kickoff_plays table: {e}")
            raise

    def get_kickoff_from_api(self, game_id: int, year: int, week: int, home_team: str = None, away_team: str = None) -> Optional[Dict]:
        """Fetches and returns the opening kickoff for a single game from the API."""
        
        try:
            # Get ALL plays for this specific week
            all_plays = self.plays_api.get_plays(
                year=year,
                week=week,
                season_type='regular'
            )

            if not all_plays:
                return None
            
            # Filter plays for the specific game_id
            game_plays = [play for play in all_plays if play.game_id == game_id]
            
            if not game_plays:
                return None
            
            # Sort plays by period, then by play_number to find the very first play
            sorted_plays = sorted(game_plays, key=lambda p: (p.period, p.play_number if p.play_number else 0))
            
            # Take the very first play of the game
            first_play = sorted_plays[0]
            
            # Determine kicking and receiving teams based on the first play
            if 'Kickoff Return' in first_play.play_type or 'Return' in first_play.play_type:
                # If it's a return play, the offense is receiving, defense is kicking
                kicking_team = first_play.defense
                receiving_team = first_play.offense
            else:
                # If it's a pure kickoff, offense is kicking, defense is receiving
                kicking_team = first_play.offense
                receiving_team = first_play.defense
            
            return {
                "game_id": game_id,
                "year": year,
                "week": week,
                "kicking_team": kicking_team,
                "receiving_team": receiving_team
            }
                
        except Exception as e:
            print(f"Error fetching plays for game {game_id}: {e}")
            return None

    def _is_fbs_team(self, team_name: str, conference: str = None) -> bool:
        """Check if a team is FBS based on team name and/or conference."""
        if not team_name:
            return False
        
        # Known FBS conferences
        fbs_conferences = {
            'SEC', 'Big Ten', 'Big 12', 'ACC', 'Pac-12', 'Pac-10',
            'American Athletic', 'American', 'AAC',
            'Conference USA', 'C-USA', 'CUSA',
            'Mid-American', 'MAC',
            'Mountain West', 'MWC',
            'Sun Belt',
            'FBS Independents', 'Independent',
            'Big East'  # Historical
        }
        
        # Check conference first if available
        if conference:
            for fbs_conf in fbs_conferences:
                if fbs_conf.lower() in conference.lower():
                    return True
        
        # Known FCS teams that might appear in data
        fcs_keywords = [
            'Abilene Christian', 'Howard', 'Delaware State', 'Florida A&M', 
            'Bethune-Cookman', 'South Carolina State', 'North Carolina A&T',
            'Norfolk State', 'Tennessee State', 'Jackson State', 'Grambling',
            'Southern', 'Prairie View'
        ]
        
        for fcs_team in fcs_keywords:
            if fcs_team.lower() in team_name.lower():
                return False
        
        # Default to FBS if we can't determine (most games in classification='fbs' query should be FBS)
        return True

    def populate_kickoff_table(self, start_year: int, end_year: int):
        """Populates the kickoff_plays table with data from the API."""
        print(f"Starting to populate kickoff_plays table from {start_year} to {end_year}...")
        
        total_games_processed = 0
        total_kickoffs_found = 0
        
        for year in range(start_year, end_year + 1):
            print(f"Processing {year} Season...")
            year_games_processed = 0
            year_kickoffs_found = 0
            
            for week in range(1, 16):  # Regular season weeks 1-15
                try:
                    # Get all FBS games for this week
                    games = self.games_api.get_games(
                        year=year, 
                        week=week, 
                        season_type='regular', 
                        classification='fbs'
                    )
                    
                    if not games:
                        continue

                    week_games_processed = 0
                    week_kickoffs_found = 0

                    for game in games:
                        # Only process completed games (games with final scores)
                        if game.home_points is None or game.away_points is None:
                            continue

                        # Check if at least one team is FBS
                        home_is_fbs = self._is_fbs_team(game.home_team, game.home_conference if hasattr(game, 'home_conference') else None)
                        away_is_fbs = self._is_fbs_team(game.away_team, game.away_conference if hasattr(game, 'away_conference') else None)
                        
                        if not (home_is_fbs or away_is_fbs):
                            continue

                        week_games_processed += 1

                        # Get kickoff data for this specific game
                        kickoff_data = self.get_kickoff_from_api(
                            game.id, 
                            game.season, 
                            game.week, 
                            game.home_team, 
                            game.away_team
                        )
                        
                        if kickoff_data:
                            # Insert or update kickoff data in database
                            self.cursor.execute("""
                                INSERT INTO kickoff_plays (game_id, year, week, kicking_team, receiving_team)
                                VALUES (%s, %s, %s, %s, %s)
                                ON DUPLICATE KEY UPDATE
                                    kicking_team = VALUES(kicking_team),
                                    receiving_team = VALUES(receiving_team)
                            """, (
                                kickoff_data['game_id'], 
                                kickoff_data['year'], 
                                kickoff_data['week'],
                                kickoff_data['kicking_team'], 
                                kickoff_data['receiving_team']
                            ))
                            week_kickoffs_found += 1
                    
                    # Commit changes for this week
                    self.db_connection.commit()
                    
                    year_games_processed += week_games_processed
                    year_kickoffs_found += week_kickoffs_found
                    
                    # Print progress every few weeks
                    if week % 5 == 0:
                        print(f"  Week {week}: Processed {week_games_processed} games, found {week_kickoffs_found} kickoffs")
                    
                except Exception as e:
                    print(f"Error processing {year}, week {week}: {e}")
                    # Rollback any partial changes for this week
                    self.db_connection.rollback()
                    continue

            print(f"{year} Season complete - Processed: {year_games_processed} games, Kickoffs found: {year_kickoffs_found}")
            total_games_processed += year_games_processed
            total_kickoffs_found += year_kickoffs_found

        print(f"Population complete - Total games processed: {total_games_processed}, Total kickoffs found: {total_kickoffs_found}")

    def get_kickoff_from_db(self, game_id: int) -> Optional[Dict]:
        """Retrieves and returns the kickoff play for a single game from the database."""
        
        try:
            # Query database for kickoff data
            self.cursor.execute("""
                SELECT * FROM kickoff_plays WHERE game_id = %s
            """, (game_id,))
            result = self.cursor.fetchone()
            
            if result:
                # Convert result tuple to dictionary using column names
                columns = [desc[0] for desc in self.cursor.description]
                kickoff_dict = dict(zip(columns, result))
                return kickoff_dict
            else:
                return None
                
        except Error as e:
            print(f"Database query failed for game {game_id}: {e}")
            return None
    
    def demonstrate_logic(self, game_id: int):
        """Demonstrates the logic using data from the database."""
        print("--- DEMONSTRATING LOGIC USING DATABASE DATA ---")
        
        kickoff_data = self.get_kickoff_from_db(game_id)
        if kickoff_data:
            print(f"Found kickoff data for Game ID: {kickoff_data['game_id']}")
            print(f"Kicking team: {kickoff_data['kicking_team']}")
            print(f"Receiving team: {kickoff_data['receiving_team']}")
            print(f"Conclusion: The team that got the ball first is: {kickoff_data['receiving_team']}")
        else:
            print("No kickoff data found in the database for this game.")

    def close_connection(self):
        """Close database connections safely."""
        try:
            if self.db_connection and self.db_connection.is_connected():
                if self.cursor:
                    self.cursor.close()
                self.db_connection.close()
                print("Database connection closed.")
        except Error as e:
            print(f"Error closing database connection: {e}")

if __name__ == "__main__":
    # API configuration
    API_KEY = "meWCW794Y9rcfCIbk8aRXkLpI35TPBpvf8uzKg9A1yKXJBryMKqx80pETU79J4xT"
    
    # Database configuration
    db_config = {
        'host': '127.0.0.1',
        'port': 3306,
        'user': 'root',
        'password': '',
        'database': 'cfb'
    }

    # Initialize processor
    processor = KickoffPlayProcessor(API_KEY, db_config)

    try:
        # Populate the database with historical kickoff data from 2014-2024
        processor.populate_kickoff_table(start_year=2014, end_year=2024)

        # Demonstrate the analysis using the populated data
        game_id_to_test = 401520145
        print(f"\nDemonstrating logic for Game ID: {game_id_to_test}")
        processor.demonstrate_logic(game_id_to_test)

    except Exception as e:
        print(f"Fatal error: {e}")
        import traceback
        traceback.print_exc()
    finally:
        # Always close database connection
        processor.close_connection()