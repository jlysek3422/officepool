# nfl.py - Enhanced error handling for Railway deployment
import pandas as pd
import requests
import logging
import os
import json
from datetime import datetime, timedelta
from dateutil import tz
import time

try:
    from config import PARTICIPANTS
except ImportError:
    PARTICIPANTS = ['Jarrett', 'Connor', 'Dad']

# Enhanced logging setup
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

class NFLAPIClient:
    def __init__(self, api_key):
        if not api_key:
            raise ValueError("API key is required")
        
        self.api_key = api_key
        self.base_url = "https://api.the-odds-api.com/v4/sports/americanfootball_nfl/odds"
        self.bookmakers_to_use = ['draftkings', 'fanduel', 'betonlineag']
        
        # Request settings for better reliability
        self.timeout = 30  # 30 second timeout
        self.max_retries = 3
        self.retry_delay = 2  # seconds
        
        logger.info(f"NFL API Client initialized with key: ...{api_key[-4:] if len(api_key) > 4 else 'invalid'}")

    def odds_to_probability(self, odds):
        """Convert American odds to implied probability"""
        try:
            if odds < 0:
                return abs(odds) / (abs(odds) + 100)
            else:
                return 100 / (odds + 100)
        except (ValueError, TypeError, ZeroDivisionError):
            logger.warning(f"Invalid odds value: {odds}")
            return 0

    def calculate_fair_probabilities(self, home_price, away_price):
        """Calculate fair probabilities removing vig"""
        home_implied = self.odds_to_probability(home_price)
        away_implied = self.odds_to_probability(away_price)
        
        overround = home_implied + away_implied
        
        if overround > 0:
            home_fair = home_implied / overround
            away_fair = away_implied / overround
        else:
            home_fair = away_fair = 0.5

        return round(home_fair, 4), round(away_fair, 4)

    def format_commence_time(self, iso_time_str):
        """Converts an ISO 8601 timestamp to a readable local format."""
        try:
            dt_object = datetime.fromisoformat(iso_time_str.replace('Z', '+00:00'))
            local_tz = tz.gettz("America/Chicago")
            local_dt = dt_object.astimezone(local_tz)
            return local_dt.strftime("%a, %b %d")
        except Exception as e:
            logger.warning(f"Error formatting time {iso_time_str}: {e}")
            return iso_time_str

    def get_current_nfl_week_range(self):
        """
        Get the current NFL week's date range with proper timezone handling.
        """
        # Use timezone-aware datetime to match API response
        chicago_tz = tz.gettz("America/Chicago")
        now = datetime.now(chicago_tz)
        
        # NFL season typically runs Sep-Feb
        # Week boundaries are usually Tuesday-Monday
        
        # Find the most recent Tuesday
        days_since_tuesday = (now.weekday() - 1) % 7
        week_start = now - timedelta(days=days_since_tuesday)
        week_start = week_start.replace(hour=0, minute=0, second=0, microsecond=0)
        
        # Week ends the following Monday
        week_end = week_start + timedelta(days=6, hours=23, minutes=59, seconds=59)
        
        logger.info(f"Looking for games from {week_start} to {week_end}")
        return week_start, week_end

    def make_api_request(self, params):
        """Make API request with retry logic and enhanced error handling."""
        for attempt in range(self.max_retries):
            try:
                logger.info(f"API attempt {attempt + 1}/{self.max_retries}")
                logger.info(f"Request URL: {self.base_url}")
                logger.info(f"Request params: {params}")
                
                response = requests.get(
                    self.base_url, 
                    params=params, 
                    timeout=self.timeout,
                    headers={
                        'User-Agent': 'NFLOfficePool/1.0',
                        'Accept': 'application/json'
                    }
                )
                
                logger.info(f"Response status: {response.status_code}")
                logger.info(f"Response headers: {dict(response.headers)}")
                
                # Check for rate limiting
                if response.status_code == 429:
                    retry_after = int(response.headers.get('retry-after', 60))
                    logger.warning(f"Rate limited. Waiting {retry_after} seconds...")
                    time.sleep(retry_after)
                    continue
                
                # Check for API key issues
                if response.status_code == 401:
                    raise ValueError("Invalid API key - check your Odds API key")
                
                # Check for other client errors
                if response.status_code >= 400:
                    error_text = response.text[:500]  # First 500 chars of error
                    raise requests.RequestException(f"API error {response.status_code}: {error_text}")
                
                response.raise_for_status()
                
                # Check if response is JSON
                try:
                    data = response.json()
                except ValueError as e:
                    logger.error(f"Non-JSON response received: {response.text[:200]}")
                    raise ValueError(f"API returned non-JSON response: {e}")
                
                logger.info(f"API returned {len(data) if isinstance(data, list) else 'unknown'} items")
                return data
                
            except requests.exceptions.Timeout:
                logger.warning(f"API request timed out (attempt {attempt + 1})")
                if attempt < self.max_retries - 1:
                    time.sleep(self.retry_delay)
                    continue
                raise
                
            except requests.exceptions.ConnectionError as e:
                logger.warning(f"Connection error (attempt {attempt + 1}): {e}")
                if attempt < self.max_retries - 1:
                    time.sleep(self.retry_delay)
                    continue
                raise
                
            except Exception as e:
                logger.error(f"Unexpected error (attempt {attempt + 1}): {e}")
                if attempt < self.max_retries - 1:
                    time.sleep(self.retry_delay)
                    continue
                raise
        
        raise Exception(f"Failed after {self.max_retries} attempts")

    def scrape(self):
        """Fetch NFL odds and filter for current week"""
        params = {
            'api_key': self.api_key,
            'regions': 'us',
            'markets': 'h2h',
            'oddsFormat': 'american'
        }

        try:
            logger.info("Fetching NFL odds from The Odds API...")
            data = self.make_api_request(params)
            
            if not isinstance(data, list):
                logger.error(f"Expected list from API, got: {type(data)}")
                return pd.DataFrame()
            
            if len(data) == 0:
                logger.warning("API returned empty list - no games available")
                return pd.DataFrame()
            
            logger.info(f"API returned {len(data)} total games")

            games_data = []
            week_start, week_end = self.get_current_nfl_week_range()
            
            for game in data:
                try:
                    # Validate required game fields
                    required_fields = ['home_team', 'away_team', 'commence_time', 'id']
                    if not all(field in game for field in required_fields):
                        logger.warning(f"Game missing required fields: {game}")
                        continue
                    
                    home_team = game['home_team']
                    away_team = game['away_team']
                    commence_time_str = game['commence_time']
                    game_id = game['id']
                    
                    # Parse commence time and ensure it's timezone-aware
                    try:
                        commence_time = datetime.fromisoformat(commence_time_str.replace('Z', '+00:00'))
                        # Convert to Chicago timezone for consistent comparison
                        chicago_tz = tz.gettz("America/Chicago")
                        commence_time = commence_time.astimezone(chicago_tz)
                    except ValueError as e:
                        logger.warning(f"Invalid commence time format: {commence_time_str}")
                        continue
                    
                    # Filter games to current week range
                    if not (week_start <= commence_time <= week_end):
                        logger.debug(f"Game outside week range: {away_team} @ {home_team}")
                        continue
                    
                    # Initialize best odds tracking
                    best_odds = {home_team: -999999, away_team: -999999}
                    
                    # Check if bookmakers exist
                    if 'bookmakers' not in game or not game['bookmakers']:
                        logger.warning(f"No bookmakers found for game: {away_team} @ {home_team}")
                        continue
                    
                    # Get best odds from available bookmakers
                    for bookmaker in game['bookmakers']:
                        if bookmaker['key'] in self.bookmakers_to_use:
                            if 'markets' not in bookmaker or not bookmaker['markets']:
                                continue
                                
                            for market in bookmaker['markets']:
                                if market['key'] == 'h2h':
                                    if 'outcomes' not in market or not market['outcomes']:
                                        continue
                                        
                                    for outcome in market['outcomes']:
                                        team_name = outcome.get('name')
                                        price = outcome.get('price')
                                        
                                        if team_name and price is not None:
                                            if price > best_odds.get(team_name, -999999):
                                                best_odds[team_name] = price
                    
                    # Only include games with valid odds from both teams
                    if best_odds[home_team] != -999999 and best_odds[away_team] != -999999:
                        away_prob, home_prob = self.calculate_fair_probabilities(
                            best_odds[away_team], best_odds[home_team]
                        )

                        game_info = {
                            'id': game_id,
                            'Game': f"{away_team} @ {home_team}",
                            'Date': self.format_commence_time(commence_time_str),
                            'Commence Time': commence_time_str,
                            'Away Team': away_team,
                            'Home Team': home_team,
                            'Win Prob Away': f"{away_prob:.1%}",
                            'Win Prob Home': f"{home_prob:.1%}"
                        }
                        
                        # Add empty pick columns for participants
                        for participant in PARTICIPANTS:
                            game_info[f'{participant}_Pick'] = ''
                            game_info[f'{participant}_Confidence'] = ''
                        
                        games_data.append(game_info)
                        logger.info(f"Added: {away_team} @ {home_team} on {self.format_commence_time(commence_time_str)}")
                    else:
                        logger.warning(f"No valid odds for game: {away_team} @ {home_team}")
                
                except Exception as e:
                    logger.error(f"Error processing individual game: {e}")
                    continue
                
            logger.info(f"Filtered to {len(games_data)} games for current week")
            
            if games_data:
                df = pd.DataFrame(games_data)
                logger.info(f"Created DataFrame with {len(df)} rows and columns: {list(df.columns)}")
                return df
            else:
                logger.warning("No games found for current week after filtering")
                return pd.DataFrame()
        
        except Exception as e:
            logger.error(f"Error in scrape method: {e}")
            logger.error(f"Full error details: {type(e).__name__}: {str(e)}")
            return pd.DataFrame()

def main():
    """Main function with enhanced error handling"""
    # Get API key from environment or hardcode
    # key removed from this archive; rotate it at the-odds-api.com
    API_KEY = os.environ.get('ODDS_API_KEY', "")
    
    if not API_KEY or API_KEY == "your_api_key_here":
        print("Error: No valid API key found. Set ODDS_API_KEY environment variable.")
        return None
    
    print("🏈 NFL Office Pool - The Odds API")
    print("=" * 50)
    
    try:
        client = NFLAPIClient(API_KEY)
        df = client.scrape()
        
        if df.empty:
            print("❌ No games extracted or API call failed.")
            print("Check the logs above for detailed error information.")
            return None
        
        print(f"\n✅ Successfully fetched {len(df)} games from The Odds API")
        print("\nCurrent week games:")
        print("-" * 50)
        
        for _, row in df.iterrows():
            print(f"{row['Game']:<35} | {row['Date']:<12} | Away: {row['Win Prob Away']}, Home: {row['Win Prob Home']}")
        
        return df
        
    except Exception as e:
        print(f"❌ Fatal error: {e}")
        logger.error(f"Fatal error in main: {e}")
        return None

if __name__ == "__main__":
    main()