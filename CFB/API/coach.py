import cfbd
import pandas as pd
import numpy as np
import mysql.connector
from mysql.connector import Error
from typing import Dict, List, Tuple, Optional
from collections import defaultdict
import warnings
warnings.filterwarnings('ignore')

class CoachFirstPossessionModel:
    """
    A standalone pipeline to model a coach's tendency to get the first possession
    of a game using a Bayesian approach.
    """
    
    def __init__(self, api_key: str, db_config: Dict):
        """
        Initializes the API and database connections.
        """
        self.api_key = api_key
        self.configuration = cfbd.Configuration(access_token=api_key)
        self.api_client = cfbd.ApiClient(self.configuration)
        
        self.games_api = cfbd.GamesApi(self.api_client)
        self.plays_api = cfbd.PlaysApi(self.api_client)
        self.coaches_api = cfbd.CoachesApi(self.api_client)
        
        try:
            self.db_connection = mysql.connector.connect(**db_config)
            self.cursor = self.db_connection.cursor()
            print("✅ Successfully connected to MySQL database.")
            self._setup_tables()
        except Error as e:
            print(f"❌ Error connecting to MySQL: {e}")
            raise

    def _setup_tables(self):
        """
        Creates or verifies the `coach_first_possession` table.
        """
        print("🔧 Setting up `coach_first_possession` table...")
        self.cursor.execute("""
            CREATE TABLE IF NOT EXISTS coach_first_possession (
                coach_name VARCHAR(255),
                season INT,
                week INT,
                games_played INT,
                got_ball_first_count INT,
                get_ball_first_prob FLOAT,
                PRIMARY KEY (coach_name, season, week)
            )
        """)
        self.db_connection.commit()
        print("✅ Table `coach_first_possession` created/verified.")
        
    def _get_coach_name(self, team_name: str, year: int) -> Optional[str]:
        """
        Retrieves the head coach for a given team and year.
        """
        try:
            coaches = self.coaches_api.get_coaches(team=team_name, year=year)
            for coach in coaches:
                return f"{coach.first_name} {coach.last_name}"
        except Exception as e:
            # Not all teams have coaches listed for every year
            pass
        return None

    def _get_first_possession_team(self, game_id: int, plays: List) -> Optional[str]:
        """
        Determines which team received the opening kickoff from a list of plays.
        """
        if plays:
            for play in plays:
                if play.game_id == game_id and play.play_type and 'Kickoff' in play.play_type:
                    # The defensive team on the kickoff play is the one that received
                    return play.defense
        return None
    
    def run_pipeline(self, start_year: int, end_year: int):
        """
        Runs the full data fetching and modeling pipeline for the specified years.
        """
        print("\n🔬 **STARTING COACH DATA PIPELINE** 🔬")
        
        coach_stats = defaultdict(lambda: {'games': 0, 'got_ball_first': 0, 'alpha': 1, 'beta': 1})
        
        for year in range(start_year, end_year + 1):
            print(f"\n--- Processing {year} Season ---")
            
            for week in range(1, 16):
                print(f"  > Processing Week {week}...")
                
                try:
                    games = self.games_api.get_games(year=year, week=week, season_type='regular', classification='fbs')
                    
                    if not games:
                        continue
                    
                    # Fetch all plays for the week to filter locally
                    all_plays_for_week = self.plays_api.get_plays(
                        year=year, 
                        week=week, 
                        season_type='regular',
                        classification='fbs'
                    )
                    
                    for game in games:
                        if game.home_points is None or game.away_points is None:
                            continue
                            
                        first_possession_team = self._get_first_possession_team(game.id, all_plays_for_week)
                        
                        if first_possession_team:
                            home_coach = self._get_coach_name(game.home_team, year)
                            away_coach = self._get_coach_name(game.away_team, year)
                            
                            if home_coach:
                                coach_stats[home_coach]['games'] += 1
                                if first_possession_team == game.home_team:
                                    coach_stats[home_coach]['got_ball_first'] += 1
                                    coach_stats[home_coach]['alpha'] += 1
                                else:
                                    coach_stats[home_coach]['beta'] += 1
                                
                                prob = coach_stats[home_coach]['alpha'] / (coach_stats[home_coach]['alpha'] + coach_stats[home_coach]['beta'])
                                
                                self.cursor.execute("""
                                    INSERT INTO coach_first_possession
                                    (coach_name, season, week, games_played, got_ball_first_count, get_ball_first_prob)
                                    VALUES (%s, %s, %s, %s, %s, %s)
                                    ON DUPLICATE KEY UPDATE
                                        games_played = VALUES(games_played),
                                        got_ball_first_count = VALUES(got_ball_first_count),
                                        get_ball_first_prob = VALUES(get_ball_first_prob)
                                """, (home_coach, year, week, coach_stats[home_coach]['games'], coach_stats[home_coach]['got_ball_first'], prob))

                            if away_coach:
                                coach_stats[away_coach]['games'] += 1
                                if first_possession_team == game.away_team:
                                    coach_stats[away_coach]['got_ball_first'] += 1
                                    coach_stats[away_coach]['alpha'] += 1
                                else:
                                    coach_stats[away_coach]['beta'] += 1
                                
                                prob = coach_stats[away_coach]['alpha'] / (coach_stats[away_coach]['alpha'] + coach_stats[away_coach]['beta'])
                                
                                self.cursor.execute("""
                                    INSERT INTO coach_first_possession
                                    (coach_name, season, week, games_played, got_ball_first_count, get_ball_first_prob)
                                    VALUES (%s, %s, %s, %s, %s, %s)
                                    ON DUPLICATE KEY UPDATE
                                        games_played = VALUES(games_played),
                                        got_ball_first_count = VALUES(got_ball_first_count),
                                        get_ball_first_prob = VALUES(get_ball_first_prob)
                                """, (away_coach, year, week, coach_stats[away_coach]['games'], coach_stats[away_coach]['got_ball_first'], prob))
                            
                    self.db_connection.commit()
                except Exception as e:
                    print(f"  ❌ Error processing games for week {week}: {e}")
                    self.db_connection.rollback()
                    continue
                    
        print("\n✅ Coach data pipeline complete.")
        
    def close_connection(self):
        """
        Closes the database connection.
        """
        if hasattr(self, 'cursor') and self.cursor:
            self.cursor.close()
        if hasattr(self, 'db_connection') and self.db_connection:
            self.db_connection.close()
        print("Database connection closed.")

if __name__ == "__main__":
    API_KEY = "meWCW794Y9rcfCIbk8aRXkLpI35TPBpvf8uzKg9A1yKXJBryMKqx80pETU79J4xT"
    
    db_config = {
        'host': '127.0.0.1',
        'port': 3306,
        'user': 'root',
        'password': '',
        'database': 'cfb'
    }
    
    pipeline = CoachFirstPossessionModel(API_KEY, db_config)
    
    try:
        pipeline.run_pipeline(start_year=2014, end_year=2024)
    except Exception as e:
        print(f"A fatal error occurred: {e}")
    finally:
        pipeline.close_connection()