# nfl.py - Using The Odds API
import pandas as pd
import requests
import logging
import os
import json
from datetime import datetime, timedelta
from dateutil import tz # You'll need to add this to your requirements.txt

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
        """
        Calculate fair probabilities from the best odds,
        removing overround (vig).
        """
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
        # Parse the ISO 8601 string, which includes a timezone
        dt_object = datetime.fromisoformat(iso_time_str.replace('Z', '+00:00'))
        
        # Convert to a local timezone (e.g., Chicago)
        local_tz = tz.gettz("America/Chicago")
        local_dt = dt_object.astimezone(local_tz)

        # Return a formatted string, e.g., "Thu, Sep 18"
        return local_dt.strftime("%a, %b %d")

    def scrape(self):
        """
        Fetches NFL odds from The Odds API, finds the best moneyline price
        from a list of bookmakers, and returns a DataFrame.
        """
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
            logger.info(f"Successfully fetched {len(data)} games.")

            games_data = []
            
            for game in data:
                home_team = game['home_team']
                away_team = game['away_team']
                commence_time = game['commence_time']
                
                best_odds = {}
                best_odds[home_team] = -999999
                best_odds[away_team] = -999999
                
                for bookmaker in game['bookmakers']:
                    if bookmaker['key'] in self.bookmakers_to_use:
                        for market in bookmaker['markets']:
                            if market['key'] == 'h2h':
                                for outcome in market['outcomes']:
                                    team_name = outcome['name']
                                    price = outcome['price']
                                    
                                    if price > best_odds[team_name]:
                                        best_odds[team_name] = price
                                        
                if best_odds[home_team] != -999999 and best_odds[away_team] != -999999:
                    away_prob, home_prob = self.calculate_fair_probabilities(best_odds[away_team], best_odds[home_team])

                    game_info = {
                        'id': game['id'],
                        'Game': f"{away_team} @ {home_team}",
                        'Date': self.format_commence_time(commence_time),
                        'Commence Time': commence_time,
                        'Away Team': away_team,
                        'Home Team': home_team,
                        'Win Prob Away': f"{away_prob:.1%}",
                        'Win Prob Home': f"{home_prob:.1%}"
                    }
                    
                    for participant in PARTICIPANTS:
                        game_info[f'{participant}_Pick'] = ''
                        game_info[f'{participant}_Confidence'] = ''
                    
                    games_data.append(game_info)
                
            if games_data:
                df = pd.DataFrame(games_data)
                
                df['Commence Time'] = pd.to_datetime(df['Commence Time'])
                
                today = datetime.now().date()
                weekday = today.weekday()
                
                if weekday < 2:
                    start_of_week = today - timedelta(days=weekday + 2)
                else:
                    start_of_week = today - timedelta(days=weekday - 2)

                end_of_week = start_of_week + timedelta(days=6)
                
                logger.info(f"Filtering for games between {start_of_week.strftime('%Y-%m-%d')} and {end_of_week.strftime('%Y-%m-%d')}")
                
                df_filtered = df[(df['Commence Time'].dt.date >= start_of_week) & (df['Commence Time'].dt.date <= end_of_week)].copy()
                
                return df_filtered
            else:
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
    print("\nClean games list:")
    print("-" * 50)
    
    for _, row in df.iterrows():
        print(f"{row['Game']:<35} | {row['Date']:<12} | Away: {row['Win Prob Away']}, Home: {row['Win Prob Home']}")
    
    return df

if __name__ == "__main__":
    main()