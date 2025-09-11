# simple_scraper.py - Quick fix to get clean game data
import pandas as pd
import time
import logging
import os
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service

try:
    from config import PARTICIPANTS
except ImportError:
    PARTICIPANTS = ['Jarrett', 'Connor', 'Dad']

# Set up logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

class SimpleNFLScraper:
    def __init__(self):
        self.url = "https://sportsbook.draftkings.com/leagues/football/nfl"
        self.driver = None
        self.data = []
    
    def setup_driver(self):
        """Setup Chrome driver"""
        logger.info("Setting up Chrome driver...")
        
        chrome_options = Options()
        chrome_options.add_argument('--headless')
        chrome_options.add_argument('--no-sandbox')
        chrome_options.add_argument('--disable-dev-shm-usage')
        chrome_options.add_argument('--disable-gpu')
        chrome_options.add_argument('--window-size=1920,1080')
        chrome_options.add_argument('--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebDriver/537.36')
        chrome_options.add_argument('--disable-blink-features=AutomationControlled')
        chrome_options.add_experimental_option("excludeSwitches", ["enable-automation"])
        chrome_options.add_experimental_option('useAutomationExtension', False)
        
        try:
            # Check for Railway/Nix environment paths first
            if os.path.exists('/nix/store'):
                # Railway with Nix packages
                chrome_bin = None
                driver_bin = None
                
                # Find chromium in nix store
                for root, dirs, files in os.walk('/nix/store'):
                    if 'chromium' in root and 'bin/chromium' in root:
                        chrome_bin = os.path.join(root, 'chromium')
                        break
                
                # Find chromedriver in nix store  
                for root, dirs, files in os.walk('/nix/store'):
                    if 'chromedriver' in files:
                        driver_bin = os.path.join(root, 'chromedriver')
                        break
                
                if chrome_bin and driver_bin:
                    chrome_options.binary_location = chrome_bin
                    service = Service(driver_bin)
                else:
                    raise Exception("Chrome/ChromeDriver not found in Nix store")
                    
            elif os.path.exists('/usr/bin/chromium-browser'):
                # Standard Linux
                chrome_options.binary_location = '/usr/bin/chromium-browser'
                service = Service('/usr/bin/chromedriver')
            elif os.path.exists('/usr/bin/google-chrome'):
                # Alternative Linux path
                chrome_options.binary_location = '/usr/bin/google-chrome'
                service = Service('/usr/bin/chromedriver')
            else:
                # Local/Mac - let selenium find Chrome
                service = None
            
            if service:
                self.driver = webdriver.Chrome(service=service, options=chrome_options)
            else:
                self.driver = webdriver.Chrome(options=chrome_options)
                
            logger.info("Chrome driver setup successful")
            return True
        except Exception as e:
            logger.error(f"Failed to setup Chrome driver: {e}")
            return False
    
    def load_page(self):
        """Load the DraftKings NFL page"""
        logger.info("Loading DraftKings NFL page...")
        self.driver.get(self.url)
        
        WebDriverWait(self.driver, 15).until(
            EC.presence_of_element_located((By.TAG_NAME, "body"))
        )
        
        time.sleep(10)
        logger.info("Page loaded successfully")
    
    def odds_to_probability(self, odds_str):
        """Convert American odds to implied probability"""
        if not odds_str:
            return 0
        
        try:
            odds_clean = str(odds_str).replace('+', '').replace('−', '-').replace('–', '-').replace(',', '')
            odds = int(odds_clean)
            
            if odds < 0:
                return abs(odds) / (abs(odds) + 100)
            else:
                return 100 / (odds + 100)
        except (ValueError, TypeError):
            return 0
    
    def calculate_fair_probabilities(self, away_odds, home_odds):
        """Calculate fair probabilities removing overround (vig)"""
        away_implied = self.odds_to_probability(away_odds)
        home_implied = self.odds_to_probability(home_odds)
        
        overround = away_implied + home_implied
        
        if overround > 0:
            away_fair = away_implied / overround
            home_fair = home_implied / overround
        else:
            away_fair = home_fair = 0.5
        
        return round(away_fair, 4), round(home_fair, 4)
    
    def clean_team_name(self, team_text):
        """Clean team name by removing city abbreviations"""
        # Remove common abbreviations
        team_text = team_text.replace('DAL Cowboys', 'Cowboys')
        team_text = team_text.replace('PHI Eagles', 'Eagles')
        team_text = team_text.replace('KC Chiefs', 'Chiefs')
        team_text = team_text.replace('LA Chargers', 'Chargers')
        team_text = team_text.replace('CIN Bengals', 'Bengals')
        team_text = team_text.replace('CLE Browns', 'Browns')
        team_text = team_text.replace('NY Giants', 'Giants')
        team_text = team_text.replace('WAS Commanders', 'Commanders')
        team_text = team_text.replace('MIN Vikings', 'Vikings')
        team_text = team_text.replace('CHI Bears', 'Bears')
        team_text = team_text.replace('BUF Bills', 'Bills')
        team_text = team_text.replace('NY Jets', 'Jets')
        team_text = team_text.replace('TB Buccaneers', 'Buccaneers')
        team_text = team_text.replace('HOU Texans', 'Texans')
        team_text = team_text.replace('MIA Dolphins', 'Dolphins')
        team_text = team_text.replace('GB Packers', 'Packers')
        team_text = team_text.replace('DET Lions', 'Lions')
        team_text = team_text.replace('BAL Ravens', 'Ravens')
        
        return team_text.strip()
    
    def extract_unique_games(self):
        """Extract unique games (no duplicates)"""
        logger.info("Extracting unique NFL games...")
        
        # Get all team names
        team_elements = self.driver.find_elements(By.CSS_SELECTOR, ".cb-market__label-inner--parlay")
        teams = [self.clean_team_name(elem.text.strip()) for elem in team_elements if elem.text.strip()]
        
        # Get moneyline odds (filter out spread odds)
        odds_elements = self.driver.find_elements(By.CSS_SELECTOR, "[data-testid='button-odds-market-board']")
        all_odds = []
        
        for odds_elem in odds_elements:
            odds_text = odds_elem.text.strip().replace('−', '-')
            try:
                odds_val = abs(int(odds_text.replace('+', '').replace('-', '')))
                # Keep moneyline odds, skip common spread odds
                if odds_val not in [110, 105, 115, 120]:
                    all_odds.append(odds_text)
            except:
                continue
        
        print(f"Found {len(teams)} teams: {teams[:20]}...")  # Show first 20
        print(f"Found {len(all_odds)} moneyline odds: {all_odds[:20]}...")  # Show first 20
        
        # Create unique games
        seen_games = set()
        games_data = []
        
        # Process teams in pairs, but avoid duplicates
        for i in range(0, len(teams) - 1, 2):
            if i + 1 < len(teams):
                away_team = teams[i]
                home_team = teams[i + 1]
                
                # Create a game signature to avoid duplicates
                game_sig = tuple(sorted([away_team, home_team]))
                
                if game_sig not in seen_games:
                    seen_games.add(game_sig)
                    
                    # Get odds
                    odds_index = len(games_data) * 2  # Two odds per game
                    away_odds = all_odds[odds_index] if odds_index < len(all_odds) else '-110'
                    home_odds = all_odds[odds_index + 1] if odds_index + 1 < len(all_odds) else '-110'
                    
                    # Calculate probabilities
                    away_prob, home_prob = self.calculate_fair_probabilities(away_odds, home_odds)
                    
                    game_data = {
                        'Game': f"{away_team} @ {home_team}",
                        'Date': 'Sunday 9/8',  # Default date - you can improve this
                        'Away Team': away_team,
                        'Home Team': home_team,
                        'Win Prob Away': f"{away_prob:.1%}",
                        'Win Prob Home': f"{home_prob:.1%}"
                    }
                    
                    # Add empty pick columns
                    for participant in PARTICIPANTS:
                        game_data[f'{participant}_Pick'] = ''
                        game_data[f'{participant}_Confidence'] = ''
                    
                    games_data.append(game_data)
                    logger.info(f"✓ Game {len(games_data)}: {away_team} @ {home_team} | {away_prob:.1%} vs {home_prob:.1%}")
                    
                    # Stop at 16 games for a typical NFL week
                    if len(games_data) >= 16:
                        break
        
        self.data = games_data
        logger.info(f"Extracted {len(games_data)} unique games")
    
    def scrape(self):
        """Main scraping function"""
        try:
            if not self.setup_driver():
                return pd.DataFrame()
            
            self.load_page()
            self.extract_unique_games()
            
            if self.data:
                df = pd.DataFrame(self.data)
                return df
            else:
                return pd.DataFrame()
                
        except Exception as e:
            logger.error(f"Error during scraping: {e}")
            import traceback
            print(f"\nFull error: {traceback.format_exc()}")
            return pd.DataFrame()
        
        finally:
            if self.driver:
                self.driver.quit()


def main():
    """Main function"""
    print("🏈 NFL Office Pool - Simple Scraper")
    print("=" * 50)
    
    scraper = SimpleNFLScraper()
    df = scraper.scrape()
    
    if df.empty:
        print("❌ No games extracted")
        return
    
    # Save to file
    filename = f"NFL_Week_1_Clean_{pd.Timestamp.now().strftime('%Y%m%d')}.csv"
    df.to_csv(filename, index=False)
    
    print(f"\n✅ Successfully scraped {len(df)} unique games")
    print(f"📁 Saved to: {filename}")
    print("\nClean games list:")
    print("-" * 50)
    
    for _, row in df.iterrows():
        print(f"{row['Game']:<35} | {row['Date']:<12} | Away: {row['Win Prob Away']}, Home: {row['Win Prob Home']}")
    
    return df


if __name__ == "__main__":
    main()
