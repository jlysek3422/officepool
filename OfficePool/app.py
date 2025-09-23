# app.py - Enhanced with week history and override functionality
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

# File paths for different data types
GAMES_FILE = 'current_games.json'
PICKS_FILE = 'picks.json'
RESULTS_FILE = 'results.json'
WEEK_HISTORY_DIR = 'week_history'

# Create week history directory if it doesn't exist
os.makedirs(WEEK_HISTORY_DIR, exist_ok=True)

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

def get_week_file_path(week_num):
    """Get the file path for a specific week's data."""
    return os.path.join(WEEK_HISTORY_DIR, f'week_{week_num}.json')

def load_week_history(week_num):
    """Load historical data for a specific week."""
    week_file = get_week_file_path(week_num)
    if os.path.exists(week_file):
        try:
            with open(week_file, 'r') as f:
                return json.load(f)
        except (IOError, json.JSONDecodeError) as e:
            logging.error(f"Error loading week {week_num}: {e}")
            return None
    return None

def save_week_history(week_num, week_data):
    """Save historical data for a specific week."""
    week_file = get_week_file_path(week_num)
    try:
        with open(week_file, 'w') as f:
            json.dump(week_data, f, indent=4)
        return True
    except IOError as e:
        logging.error(f"Error saving week {week_num}: {e}")
        return False

def get_current_week():
    """Calculate current NFL week based on season start."""
    from datetime import datetime, timedelta
    
    # NFL 2024 season started roughly September 5th
    season_start = datetime(2024, 9, 5)
    now = datetime.now()
    
    # Calculate weeks since season start
    weeks_diff = (now - season_start).days // 7
    return max(1, weeks_diff + 1)

def update_games_on_startup():
    """Fetch latest game data on startup."""
    try:
        logging.info("Fetching latest NFL games...")
        api_key = "49443bdef32b9d521170da50423e18de"
        client = NFLAPIClient(api_key)
        
        games_df = client.scrape()
        
        if not games_df.empty:
            # Convert datetime objects to strings for JSON serialization
            games_df['Commence Time'] = games_df['Commence Time'].apply(lambda x: x.isoformat())
            new_games = games_df.to_dict('records')
            save_games(new_games)
            logging.info(f"Successfully updated {len(new_games)} games.")
        else:
            logging.warning("No games fetched. Using cached data if available.")
            if not os.path.exists(GAMES_FILE):
                save_games([])
            
    except Exception as e:
        logging.error(f"Error during game update: {e}")

# Update games on startup
update_games_on_startup()

@app.route('/')
def index():
    return render_template('interface.html', participants=PARTICIPANTS)

@app.route('/api/games')
def get_games():
    """API endpoint to get current week's games."""
    games = load_games()
    return jsonify(games)

@app.route('/api/games/refresh', methods=['POST'])
def refresh_games():
    """Force refresh games from API."""
    try:
        update_games_on_startup()
        games = load_games()
        return jsonify({'status': 'success', 'games': games, 'count': len(games)})
    except Exception as e:
        logging.error(f"Error refreshing games: {e}")
        return jsonify({'status': 'error', 'message': str(e)}), 500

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
            
            pick_data = {
                'team': pick,
                'confidence': confidence,
                'timestamp': datetime.now().isoformat()
            }
            
            # Check if this is an override (for missing picks)
            if data.get('override'):
                pick_data['overridden'] = True
                pick_data['overriddenAt'] = datetime.now().isoformat()
            
            picks[participant][game_id] = pick_data
            save_picks(picks)
            return jsonify({'status': 'success'}), 200

    # GET request - return picks in format expected by frontend
    picks = load_picks()
    formatted_picks = {}
    for participant, participant_picks in picks.items():
        formatted_picks[participant] = {}
        for game_id, pick_data in participant_picks.items():
            formatted_picks[participant][game_id] = {
                'team': pick_data.get('team', pick_data.get('pick')),
                'confidence': pick_data.get('confidence'),
                'overridden': pick_data.get('overridden', False),
                'timestamp': pick_data.get('timestamp')
            }
    return jsonify({'picks': formatted_picks})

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

@app.route('/api/week/<int:week_num>')
def get_week_history(week_num):
    """Get historical data for a specific week."""
    week_data = load_week_history(week_num)
    if week_data:
        return jsonify(week_data)
    else:
        return jsonify({
            'games': [],
            'picks': {p: {} for p in PARTICIPANTS},
            'results': {},
            'teamPicks': {},
            'week': week_num,
            'error': 'No data found for this week'
        }), 404

@app.route('/api/week/<int:week_num>/finalize', methods=['POST'])
def finalize_week(week_num):
    """Finalize and save a week's data to history."""
    try:
        # Get current data
        games = load_games()
        picks = load_picks()
        results = load_results()
        
        # Calculate team picks (you'll need to implement this)
        team_picks = calculate_team_picks(games, picks)
        
        # Calculate scores
        scores = calculate_week_scores(games, picks, results, team_picks)
        
        week_data = {
            'week': week_num,
            'games': games,
            'picks': picks,
            'results': results,
            'teamPicks': team_picks,
            'scores': scores,
            'finalizedAt': datetime.now().isoformat(),
            'metadata': {
                'totalGames': len(games),
                'completedGames': len([r for r in results.values() if r]),
                'participantCounts': {p: len(picks.get(p, {})) for p in PARTICIPANTS}
            }
        }
        
        success = save_week_history(week_num, week_data)
        
        if success:
            return jsonify({'status': 'success', 'week': week_num, 'data': week_data})
        else:
            return jsonify({'status': 'error', 'message': 'Failed to save week data'}), 500
            
    except Exception as e:
        logging.error(f"Error finalizing week {week_num}: {e}")
        return jsonify({'status': 'error', 'message': str(e)}), 500

@app.route('/api/weeks')
def list_available_weeks():
    """Get list of available historical weeks."""
    available_weeks = []
    current_week = get_current_week()
    
    for week in range(1, current_week + 1):
        week_file = get_week_file_path(week)
        if os.path.exists(week_file):
            available_weeks.append({
                'week': week,
                'hasData': True,
                'filePath': week_file
            })
        else:
            available_weeks.append({
                'week': week,
                'hasData': False
            })
    
    return jsonify({
        'currentWeek': current_week,
        'availableWeeks': available_weeks
    })

def calculate_team_picks(games, picks):
    """Calculate team picks based on individual player picks."""
    team_picks = {}
    
    for game in games:
        game_id = game['id']
        team_votes = {'away': [], 'home': []}
        
        # Collect votes for each team
        for participant in PARTICIPANTS:
            participant_picks = picks.get(participant, {})
            game_pick = participant_picks.get(game_id)
            
            if game_pick and game_pick.get('team') and game_pick.get('confidence'):
                if game_pick['team'] == game['Away Team']:
                    team_votes['away'].append(int(game_pick['confidence']))
                elif game_pick['team'] == game['Home Team']:
                    team_votes['home'].append(int(game_pick['confidence']))
        
        # Determine team pick using your existing logic
        if team_votes['away'] or team_votes['home']:
            away_sum = sum(team_votes['away'])
            home_sum = sum(team_votes['home'])
            
            if len(team_votes['away']) > len(team_votes['home']):
                team_pick = game['Away Team']
                raw_confidence = away_sum - home_sum
            elif len(team_votes['home']) > len(team_votes['away']):
                team_pick = game['Home Team']
                raw_confidence = home_sum - away_sum
            else:
                # Tie - go with higher sum
                if away_sum >= home_sum:
                    team_pick = game['Away Team']
                    raw_confidence = away_sum - home_sum
                else:
                    team_pick = game['Home Team']
                    raw_confidence = home_sum - away_sum
            
            team_picks[game_id] = {
                'pick': team_pick,
                'rawConfidence': raw_confidence,
                'game': game
            }
    
    # Assign final confidence rankings
    sorted_picks = sorted(team_picks.items(), key=lambda x: (x[1]['rawConfidence'], x[1]['game']['Commence Time']))
    
    for i, (game_id, pick_data) in enumerate(sorted_picks):
        team_picks[game_id]['confidence'] = i + 1
    
    return team_picks

def calculate_week_scores(games, picks, results, team_picks):
    """Calculate scores for all participants and team."""
    scores = {participant: 0 for participant in PARTICIPANTS}
    scores['Team'] = 0
    
    for game in games:
        game_id = game['id']
        winner = results.get(game_id)
        
        if not winner:
            continue
        
        # Calculate individual scores
        for participant in PARTICIPANTS:
            participant_picks = picks.get(participant, {})
            game_pick = participant_picks.get(game_id)
            
            if game_pick and game_pick.get('team') == winner:
                scores[participant] += int(game_pick.get('confidence', 0))
        
        # Calculate team score
        team_pick = team_picks.get(game_id)
        if team_pick and team_pick.get('pick') == winner:
            scores['Team'] += int(team_pick.get('confidence', 0))
    
    return scores

@app.route('/api/override', methods=['POST'])
def save_override():
    """Save an override pick for a player who missed making picks."""
    try:
        data = request.json
        participant = data.get('participant')
        game_id = data.get('game_id')
        team = data.get('team')
        confidence = data.get('confidence')
        
        if not all([participant, game_id, team, confidence]):
            return jsonify({'status': 'error', 'message': 'Missing required data'}), 400
        
        with picks_lock:
            picks = load_picks()
            
            if participant not in picks:
                picks[participant] = {}
            
            picks[participant][game_id] = {
                'team': team,
                'confidence': confidence,
                'overridden': True,
                'overriddenAt': datetime.now().isoformat(),
                'overriddenBy': 'admin'  # You could track who made the override
            }
            
            save_picks(picks)
        
        return jsonify({'status': 'success'}), 200
        
    except Exception as e:
        logging.error(f"Error saving override: {e}")
        return jsonify({'status': 'error', 'message': str(e)}), 500

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=os.environ.get('PORT', 5000))