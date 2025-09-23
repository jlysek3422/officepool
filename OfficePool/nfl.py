# nfl.py - Using The Odds API with better game filtering
import pandas as pd
import requests
import logging
import os
import json
from datetime import datetime, timedelta
from dateutil import tz

try:
    from config import PARTICIPANTS
except ImportError:
    PARTICIPANTS = ['Jarrett', 'Connor', 'Dad']

# Set up logging for detailed debugging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

class NFLAPIClient:
    def __init__(self, api_key):
        self.api_key = api_key
        self.base_url = "https://api.the-odds-api.com/v4/sports/americanfootball_nfl/odds"
        self.bookmakers_to_use = ['draftkings', 'fanduel', 'betonlineag']

    def odds_to_probability(self, odds):
        """Convert American odds to implied probability"""
        try:
            if odds < 0:
                return abs(odds) / (abs(odds) + 100)
            else:
                return 100 / (odds + 100)
        except (ValueError, TypeError):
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
        dt_object = datetime.fromisoformat(iso_time_str.replace('Z', '+00:00'))
        local_tz = tz.gettz("America/Chicago")
        local_dt = dt_object.astimezone(local_tz)
        return local_dt.strftime("%a, %b %d")

    def get_current_nfl_week_range(self):
        """
        Get the current NFL week's date range.
        This is more accurate than simple date math.
        """
        now = datetime.now()
        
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
            response = requests.get(self.base_url, params=params)
            response.raise_for_status()

            data = response.json()
            logger.info(f"API returned {len(data)} total games")

            games_data = []
            week_start, week_end = self.get_current_nfl_week_range()
            
            for game in data:
                home_team = game['home_team']
                away_team = game['away_team']
                commence_time_str = game['commence_time']
                commence_time = datetime.fromisoformat(commence_time_str.replace('Z', '+00:00'))
                
                # Filter games to current week range
                if not (week_start <= commence_time <= week_end):
                    continue
                
                best_odds = {}
                best_odds[home_team] = -999999
                best_odds[away_team] = -999999
                
                # Get best odds from available bookmakers
                for bookmaker in game['bookmakers']:
                    if bookmaker['key'] in self.bookmakers_to_use:
                        for market in bookmaker['markets']:
                            if market['key'] == 'h2h':
                                for outcome in market['outcomes']:
                                    team_name = outcome['name']
                                    price = outcome['price']
                                    
                                    if price > best_odds[team_name]:
                                        best_odds[team_name] = price
                                        
                # Only include games with valid odds
                if best_odds[home_team] != -999999 and best_odds[away_team] != -999999:
                    away_prob, home_prob = self.calculate_fair_probabilities(best_odds[away_team], best_odds[home_team])

                    game_info = {
                        'id': game['id'],
                        'Game': f"{away_team} @ {home_team}",
                        'Date': self.format_commence_time(commence_time_str),
                        'Commence Time': commence_time_str,
                        'Away Team': away_team,
                        'Home Team': home_team,
                        'Win Prob Away': f"{away_prob:.1%}",
                        'Win Prob Home': f"{home_prob:.1%}"
                    }
                    
                    # Add empty pick columns
                    for participant in PARTICIPANTS:
                        game_info[f'{participant}_Pick'] = ''
                        game_info[f'{participant}_Confidence'] = ''
                    
                    games_data.append(game_info)
                    logger.info(f"Added: {away_team} @ {home_team} on {self.format_commence_time(commence_time_str)}")
                
            logger.info(f"Filtered to {len(games_data)} games for current week")
            
            if games_data:
                df = pd.DataFrame(games_data)
                return df
            else:
                logger.warning("No games found for current week")
                return pd.DataFrame()
        
        except requests.exceptions.RequestException as e:
            logger.error(f"Error fetching data from API: {e}")
            return pd.DataFrame()

def main():
    """Main function"""
    API_KEY = "49443bdef32b9d521170da50423e18de"
    
    print("🏈 NFL Office Pool - The Odds API")
    print("=" * 50)
    
    client = NFLAPIClient(API_KEY)
    df = client.scrape()
    
    if df.empty:
        print("❌ No games extracted or API call failed.")
        return
    
    print(f"\n✅ Successfully fetched {len(df)} games from The Odds API")
    print("\nCurrent week games:")
    print("-" * 50)
    
    for _, row in df.iterrows():
        print(f"{row['Game']:<35} | {row['Date']:<12} | Away: {row['Win Prob Away']}, Home: {row['Win Prob Home']}")
    
    return df

if __name__ == "__main__":
    main()