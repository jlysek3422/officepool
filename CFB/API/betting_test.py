import cfbd
import pandas as pd
from typing import Dict, List, Tuple
from collections import defaultdict
import warnings

warnings.filterwarnings('ignore')

class CFBProviderChecker:
    """
    A tool to check which betting providers are available in the
    College Football Data API for specific years.
    """
    
    def __init__(self, api_key: str):
        """
        Initializes the API client.
        """
        self.api_key = api_key
        self.configuration = cfbd.Configuration(access_token=api_key)
        self.api_client = cfbd.ApiClient(self.configuration)
        
        self.betting_api = cfbd.BettingApi(self.api_client)
        print("✅ API connection initialized.")

    def get_providers_for_year(self, year: int) -> Dict[int, List[str]]:
        """
        Fetches betting lines for a given year and returns a dictionary of 
        unique providers for each week.
        """
        print(f"\n🔍 Searching for betting providers for the {year} season...")
        
        providers_by_week = defaultdict(set)
        
        # The regular season typically has 15 weeks.
        for week in range(1, 16):
            try:
                print(f"  - Fetching betting lines for Week {week}...")
                betting_lines = self.betting_api.get_lines(year=year, week=week)
                
                if betting_lines:
                    for bet_game in betting_lines:
                        if hasattr(bet_game, 'lines') and bet_game.lines:
                            for line in bet_game.lines:
                                if hasattr(line, 'provider') and line.provider:
                                    providers_by_week[week].add(line.provider)
            
            except Exception as e:
                print(f"  ❌ An error occurred while fetching week {week}: {e}")
                # Continue to the next week even if one fails
                continue
        
        # Convert sets to lists for clean printing
        return {week: sorted(list(providers)) for week, providers in providers_by_week.items()}


# Main execution
if __name__ == "__main__":
    API_KEY = "meWCW794Y9rcfCIbk8aRXkLpI35TPBpvf8uzKg9A1yKXJBryMKqx80pETU79J4xT"

    provider_checker = CFBProviderChecker(API_KEY)
    
    try:
        # Check providers for 2019
        providers_2019 = provider_checker.get_providers_for_year(2019)
        print("\n--- Available Providers for 2019 ---")
        for week, providers in providers_2019.items():
            if providers:
                print(f"Week {week}: {', '.join(providers)}")
            else:
                print(f"Week {week}: No providers found.")

        # Check providers for 2021
        providers_2021 = provider_checker.get_providers_for_year(2021)
        print("\n--- Available Providers for 2021 ---")
        for week, providers in providers_2021.items():
            if providers:
                print(f"Week {week}: {', '.join(providers)}")
            else:
                print(f"Week {week}: No providers found.")
                
    except Exception as e:
        print(f"\n❌ A fatal error occurred: {e}")