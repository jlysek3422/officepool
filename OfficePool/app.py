# app.py
from flask import Flask, render_template, jsonify, request
import os
import json
import logging
from nfl import NFLAPIClient
from datetime import datetime
import threading

picks_lock = threading.Lock()

app = Flask(__name__, template_folder='.')
app.config['ENV'] = 'production'
app.config['DEBUG'] = False

PARTICIPANTS = ['Jarrett', 'Connor', 'Dad']

GAMES_FILE = 'current_games.json'
PICKS_FILE = 'picks.json'
RESULTS_FILE = 'results.json'

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

def load_games():
    """Load games from the JSON file."""
    if os.path.exists(GAMES_FILE):
        try:
            with open(GAMES_FILE, 'r') as f:
                return json.load(f)
        except (IOError, json.JSONDecodeError) as e:
            logging.error(f"Error loading {GAMES_FILE}: {e}")
            return []
    return []

def save_games(games):
    """Save games to the JSON file."""
    with open(GAMES_FILE, 'w') as f:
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
        
def load_results():
    """Load results from the JSON file."""
    if os.path.exists(RESULTS_FILE):
        try:
            with open(RESULTS_FILE, 'r') as f:
                return json.load(f)
        except (IOError, json.JSONDecodeError) as e:
            logging.error(f"Error loading {RESULTS_FILE}: {e}")
            return {}
    return {}

def save_results(results):
    """Save results to the JSON file."""
    with open(RESULTS_FILE, 'w') as f:
        json.dump(results, f, indent=4)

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
            games_df['Commence Time'] = games_df['Commence Time'].apply(lambda x: x.isoformat())
            new_games = games_df.to_dict('records')
            save_games(new_games)
            logging.info("Successfully updated game data.")
        else:
            logging.error("Failed to fetch new games. Serving cached data.")
            if not os.path.exists(GAMES_FILE):
                save_games([])
            
    except Exception as e:
        logging.error(f"An error occurred during startup data update: {e}")

update_games_on_startup()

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
    """API endpoint to save and retrieve picks with thread safety."""
    if request.method == 'POST':
        # Use lock to prevent concurrent file access
        with picks_lock:
            picks = load_picks()
            data = request.json
            participant = data.get('participant')
            game_id = data.get('game_id')
            pick = data.get('pick')
            confidence = data.get('confidence')

            # Check if all required fields are present
            if not all([participant, game_id, pick, confidence]):
                return jsonify({'status': 'error', 'message': 'Invalid pick data'}), 400

            if participant not in picks:
                picks[participant] = {}
            
            picks[participant][game_id] = {
                'team': pick,  # Changed from 'pick' to 'team' to match frontend
                'confidence': confidence
            }
            save_picks(picks)
            return jsonify({'status': 'success'}), 200

    picks = load_picks()
    # Return in format expected by frontend
    formatted_picks = {}
    for participant, participant_picks in picks.items():
        formatted_picks[participant] = {}
        for game_id, pick_data in participant_picks.items():
            formatted_picks[participant][game_id] = {
                'team': pick_data.get('team', pick_data.get('pick')),  # Handle both formats
                'confidence': pick_data.get('confidence')
            }
    return jsonify({'picks': formatted_picks})

@app.route('/api/season', methods=['GET', 'POST'])
def handle_season():
    """API endpoint to save and retrieve season data."""
    SEASON_FILE = 'season_data.json'
    
    if request.method == 'POST':
        season_data = {}
        if os.path.exists(SEASON_FILE):
            try:
                with open(SEASON_FILE, 'r') as f:
                    season_data = json.load(f)
            except:
                season_data = {}
        
        data = request.json
        week_num = data.get('week')
        week_data = data.get('data')
        
        if not season_data.get('weeks'):
            season_data['weeks'] = {}
        
        season_data['weeks'][str(week_num)] = week_data
        
        with open(SEASON_FILE, 'w') as f:
            json.dump(season_data, f, indent=4)
        
        return jsonify({'status': 'success'}), 200
    
    # GET request
    if os.path.exists(SEASON_FILE):
        try:
            with open(SEASON_FILE, 'r') as f:
                return jsonify(json.load(f))
        except:
            return jsonify({'weeks': {}})
    return jsonify({'weeks': {}})
@app.route('/api/results', methods=['GET', 'POST'])
def handle_results():
    """API endpoint to save and retrieve results."""
    if request.method == 'POST':
        results = load_results()
        data = request.json
        winner = data.get('winner')
        game_id = data.get('game_id')

        if not all([winner, game_id]):
            return jsonify({'status': 'error', 'message': 'Invalid result data'}), 400

        results[game_id] = winner
        save_results(results)
        return jsonify({'status': 'success'}), 200
        
    results = load_results()
    return jsonify(results)

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=os.environ.get('PORT', 5000))