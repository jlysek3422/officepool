# app.py
from flask import Flask, render_template, jsonify, request
import os
import json
import logging
from nfl import NFLAPIClient 
from datetime import datetime

app = Flask(__name__, template_folder='.')
app.config['ENV'] = 'production'
app.config['DEBUG'] = False

PARTICIPANTS = ['Jarrett', 'Connor', 'Dad']

GAMES_FILE = 'current_games.json'
PICKS_FILE = 'picks.json'

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

def load_games():
    """Load games from the JSON file."""
    if os.path.exists(GAMES_FILE):
        try:
            with open(GAMES_FILE, 'r') as f:
                # Handle case where file might be empty or corrupted
                return json.load(f)
        except (IOError, json.JSONDecodeError) as e:
            logging.error(f"Error loading {GAMES_FILE}: {e}")
            return []
    return []

def save_games(games):
    """Save games to the JSON file."""
    with open(GAMES_FILE, 'w') as f:
        # Use a custom encoder or serialize the DataFrame to JSON directly
        # Pandas to_json() is safer but for a simple fix, convert the Timestamp
        json.dump(games, f, indent=4)

def load_picks():
    """Load picks from the JSON file."""
    if os.path.exists(PICKS_FILE):
        try:
            with open(PICKS_FILE, 'r') as f:
                return json.load(f)
        except (IOError, json.JSONDecodeError) as e:
            logging.error(f"Error loading {PICKS_FILE}: {e}")
            return {p: {} for p in PARTICIPANTS}
    return {p: {} for p in PARTICIPANTS}

def save_picks(picks):
    """Save picks to the JSON file."""
    with open(PICKS_FILE, 'w') as f:
        json.dump(picks, f, indent=4)

# --- App Startup Logic ---
def update_games_on_startup():
    """
    This function runs the NFL scraper to fetch the latest game data
    and updates the games JSON file.
    """
    try:
        logging.info("Running NFL API client to update game data on startup...")
        api_key = "49443bdef32b9d521170da50423e18de"
        client = NFLAPIClient(api_key)
        
        games_df = client.scrape()
        
        if not games_df.empty:
            # Convert the Timestamp object to a string before saving
            games_df['Commence Time'] = games_df['Commence Time'].apply(lambda x: x.isoformat())
            
            new_games = games_df.to_dict('records')
            save_games(new_games)
            logging.info("Successfully updated game data.")
        else:
            logging.error("Failed to fetch new games. Serving cached data.")
            # If the scrape fails, do not overwrite the existing file
            if not os.path.exists(GAMES_FILE):
                save_games([]) # Create an empty file if it doesn't exist
            
    except Exception as e:
        logging.error(f"An error occurred during startup data update: {e}")

# Call the update function when the app first starts.
update_games_on_startup()

# --- Flask Routes ---
@app.route('/')
def index():
    return render_template('interface.html', participants=PARTICIPANTS)

@app.route('/api/games')
def get_games():
    """API endpoint to get the list of games."""
    games = load_games()
    return jsonify(games)

@app.route('/api/picks', methods=['GET', 'POST'])
def handle_picks():
    """API endpoint to save and retrieve picks."""
    if request.method == 'POST':
        picks = load_picks()
        data = request.json
        participant = data.get('participant')
        game_id = data.get('game_id')
        pick = data.get('pick')
        confidence = data.get('confidence')

        if participant and game_id and pick:
            if participant not in picks:
                picks[participant] = {}
            
            picks[participant][game_id] = {
                'pick': pick,
                'confidence': confidence
            }
            save_picks(picks)
            return jsonify({'status': 'success'}), 200
        return jsonify({'status': 'error', 'message': 'Invalid pick data'}), 400

    picks = load_picks()
    return jsonify(picks)

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=os.environ.get('PORT', 5000))