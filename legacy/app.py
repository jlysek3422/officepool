# app.py - Complete Flask application with season management system
from flask import Flask, render_template, jsonify, request
import os
import json
import logging
from nfl import NFLAPIClient
from datetime import datetime, timedelta
import threading
import traceback
from dateutil import tz

# Thread lock for picks file access
picks_lock = threading.Lock()

app = Flask(__name__, template_folder='.')
app.config['ENV'] = 'production'
app.config['DEBUG'] = False

PARTICIPANTS = ['Jarrett', 'Connor', 'Dad']

# File paths for different data types
GAMES_FILE = 'current_games.json'
PICKS_FILE = 'picks.json'
RESULTS_FILE = 'results.json'
SEASON_FILE = 'season_2025.json'

# Enhanced logging setup
logging.basicConfig(
    level=logging.INFO, 
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(),  # Console output for Railway logs
        logging.FileHandler('app.log') if os.access('.', os.W_OK) else logging.NullHandler()
    ]
)
logger = logging.getLogger(__name__)

def get_current_nfl_week():
    """
    Calculate current NFL week based on season start.
    NFL 2024 season started September 5, 2024 (Thursday of Week 1)
    """
    season_start = datetime(2024, 9, 5)  # Week 1 Thursday
    now = datetime.now()
    
    # Calculate days since season start
    days_since_start = (now - season_start).days
    
    # NFL weeks run Thursday to Wednesday
    # Week 1: Sept 5-11, Week 2: Sept 12-18, etc.
    current_week = max(1, (days_since_start // 7) + 1)
    
    # Determine what day of the NFL week we're in (0=Thursday, 6=Wednesday)
    week_start = season_start + timedelta(weeks=current_week-1)
    days_into_week = (now - week_start).days
    
    return {
        'current_week': current_week,
        'days_into_week': days_into_week,
        'week_start': week_start.isoformat(),
        'is_tuesday_or_later': days_into_week >= 5  # Tuesday is day 5 after Thursday start
    }

def should_auto_save_week():
    """Check if we should auto-save the current week (Tuesday or later)"""
    week_info = get_current_nfl_week()
    return week_info['is_tuesday_or_later']

def auto_save_completed_week():
    """Automatically save the previous week if it's Tuesday or later"""
    try:
        logger.info("=== AUTO-SAVE DEBUG START ===")
        week_info = get_current_nfl_week()
        logger.info(f"Week info: {week_info}")
        
        # Only archive if Tuesday or later and we have meaningful data
        if week_info['is_tuesday_or_later'] and week_info['current_week'] > 1:
            previous_week = week_info['current_week'] - 1
            logger.info(f"Checking if should auto-save week {previous_week}")
            
            # Check if this week was already archived BEFORE loading current data
            season_data = load_season_data()
            week_key = str(previous_week)
            
            if week_key in season_data.get('weeks', {}) and season_data['weeks'][week_key].get('completed'):
                logger.info(f"Week {previous_week} already archived, skipping")
                # Don't clear data here - let user decide when to clear
                return
            
            # Load current week data that needs archiving
            games = load_games()
            picks = load_picks()
            results = load_results()
            
            logger.info(f"Current data - Games: {len(games)}, Picks: {sum(len(p) for p in picks.values())}")
            
            # Archive if there's meaningful data
            if games and any(any(player_picks.values()) for player_picks in picks.values()):
                logger.info(f"Archiving week {previous_week} data")
                
                # Convert current data to season format
                archived_games = []
                for game in games:
                    game_entry = {
                        'id': game['id'],
                        'away_team': game.get('Away Team', ''),
                        'home_team': game.get('Home Team', ''),
                        'date': game.get('Commence Time', ''),
                        'winner': results.get(game['id'], '')
                    }
                    
                    # Add each participant's pick
                    for participant in PARTICIPANTS:
                        pick = picks.get(participant, {}).get(game['id'], {})
                        game_entry[participant] = {
                            'team': pick.get('team', ''),
                            'confidence': pick.get('confidence', '')
                        }
                    
                    archived_games.append(game_entry)
                
                # Save to season data
                season_data['weeks'][week_key] = {
                    'week': previous_week,
                    'games': archived_games,
                    'completed': True,
                    'archivedAt': datetime.now().isoformat()
                }
                
                # Update cumulative totals
                season_data['cumulativeTotals'] = calculate_cumulative_totals(season_data['weeks'])
                save_season_data(season_data)
                
                logger.info(f"Successfully auto-archived week {previous_week} with {len(archived_games)} games")
                
                # DON'T automatically clear - let new games refresh handle that
                logger.info("Week archived but not clearing data yet - waiting for new games")
            else:
                logger.info("No meaningful data to archive")
        else:
            logger.info(f"Not time to archive: week={week_info['current_week']}, tuesday={week_info['is_tuesday_or_later']}")
        
        logger.info("=== AUTO-SAVE DEBUG END ===")
                
    except Exception as e:
        logger.error(f"Error in auto-save: {e}")
        logger.error(f"Full traceback: {traceback.format_exc()}")

def clear_current_week_data():
    """Clear current picks and results for new week"""
    try:
        # Clear picks but keep games structure
        empty_picks = {participant: {} for participant in PARTICIPANTS}
        save_picks(empty_picks)
        
        # Clear results
        save_results({})
        
        # Clear games to force refresh
        if os.path.exists(GAMES_FILE):
            os.remove(GAMES_FILE)
        
        logger.info("Cleared current week data for new week")
        
    except Exception as e:
        logger.error(f"Error clearing current week data: {e}")

def load_games():
    """Load games from the JSON file."""
    if os.path.exists(GAMES_FILE):
        try:
            with open(GAMES_FILE, 'r') as f:
                data = json.load(f)
                logger.info(f"Loaded {len(data)} games from {GAMES_FILE}")
                return data
        except (IOError, json.JSONDecodeError) as e:
            logger.error(f"Error loading {GAMES_FILE}: {e}")
            return []
    logger.warning(f"{GAMES_FILE} does not exist")
    return []

def save_games(games):
    """Save games to the JSON file."""
    try:
        with open(GAMES_FILE, 'w') as f:
            json.dump(games, f, indent=4)
        logger.info(f"Saved {len(games)} games to {GAMES_FILE}")
    except Exception as e:
        logger.error(f"Error saving games: {e}")
        raise

def load_picks():
    """Load picks from the JSON file."""
    if os.path.exists(PICKS_FILE):
        try:
            with open(PICKS_FILE, 'r') as f:
                data = json.load(f)
                # Ensure all participants have empty dicts if no picks exist
                for participant in PARTICIPANTS:
                    if participant not in data:
                        data[participant] = {}
                return data
        except (IOError, json.JSONDecodeError) as e:
            logger.error(f"Error loading {PICKS_FILE}: {e}")
            return {p: {} for p in PARTICIPANTS}
    return {p: {} for p in PARTICIPANTS}

def save_picks(picks):
    """Save picks to the JSON file."""
    try:
        with open(PICKS_FILE, 'w') as f:
            json.dump(picks, f, indent=4)
    except Exception as e:
        logger.error(f"Error saving picks: {e}")
        
def load_results():
    """Load results from the JSON file."""
    if os.path.exists(RESULTS_FILE):
        try:
            with open(RESULTS_FILE, 'r') as f:
                return json.load(f)
        except (IOError, json.JSONDecodeError) as e:
            logger.error(f"Error loading {RESULTS_FILE}: {e}")
            return {}
    return {}

def save_results(results):
    """Save results to the JSON file."""
    try:
        with open(RESULTS_FILE, 'w') as f:
            json.dump(results, f, indent=4)
    except Exception as e:
        logger.error(f"Error saving results: {e}")

def load_season_data():
    """Load season data from file."""
    if os.path.exists(SEASON_FILE):
        try:
            with open(SEASON_FILE, 'r') as f:
                data = json.load(f)
                logger.info(f"Loaded season data with {len(data.get('weeks', {}))} weeks")
                return data
        except (IOError, json.JSONDecodeError) as e:
            logger.error(f"Error loading season data: {e}")
    
    # Return empty season structure
    return {
        'year': 2025,
        'weeks': {},
        'cumulativeTotals': {participant: 0 for participant in PARTICIPANTS}
    }

def save_season_data(season_data):
    """Save season data to file."""
    try:
        with open(SEASON_FILE, 'w') as f:
            json.dump(season_data, f, indent=4)
        logger.info("Season data saved successfully")
    except Exception as e:
        logger.error(f"Error saving season data: {e}")
        raise

def calculate_cumulative_totals(weeks_data):
    """Calculate cumulative point totals across all completed weeks."""
    totals = {participant: 0 for participant in PARTICIPANTS}
    
    for week_num, week_data in weeks_data.items():
        if not week_data.get('completed'):
            continue
            
        for game in week_data.get('games', []):
            winner = game.get('winner')
            if not winner:
                continue
                
            # Add points for each participant who picked correctly
            for participant in PARTICIPANTS:
                pick_data = game.get(participant, {})
                if pick_data.get('team') == winner and pick_data.get('confidence'):
                    try:
                        points = int(pick_data.get('confidence', 0))
                        totals[participant] += points
                    except (ValueError, TypeError):
                        continue
    
    return totals

def update_games_on_startup():
    """Fetch latest game data on startup with enhanced error handling."""
    try:
        logger.info("Starting game update process...")
        
        # Get API key from environment variable first, fall back to hardcoded
        # key removed from this archive; rotate it at the-odds-api.com
        api_key = os.environ.get('ODDS_API_KEY', "")
        
        if not api_key:
            raise ValueError("No API key found in environment or code")
        
        logger.info("Creating NFL API client...")
        client = NFLAPIClient(api_key)
        
        logger.info("Calling API to scrape games...")
        games_df = client.scrape()
        
        if games_df is None:
            raise ValueError("API returned None - check API connectivity")
        
        if games_df.empty:
            logger.warning("API returned empty DataFrame")
            # Create empty games file so app doesn't crash
            save_games([])
            return
        
        logger.info(f"API returned {len(games_df)} games")
        
        # Convert datetime objects to strings for JSON serialization
        if 'Commence Time' in games_df.columns:
            # Only convert if it's actually datetime objects, not strings
            if not games_df.empty and hasattr(games_df['Commence Time'].iloc[0], 'isoformat'):
                games_df['Commence Time'] = games_df['Commence Time'].apply(
                    lambda x: x.isoformat() if hasattr(x, 'isoformat') else str(x)
                )
        
        new_games = games_df.to_dict('records')
        save_games(new_games)
        logger.info(f"Successfully updated {len(new_games)} games.")
        
    except Exception as e:
        logger.error(f"Error during game update: {e}")
        logger.error(f"Full traceback: {traceback.format_exc()}")
        
        # Try to create an empty games file so the app can still start
        try:
            if not os.path.exists(GAMES_FILE):
                logger.info("Creating empty games file to allow app startup")
                save_games([])
        except Exception as save_error:
            logger.error(f"Could not create empty games file: {save_error}")

# Only update games on startup if we're not in a test environment
if not os.environ.get('TESTING'):
    logger.info("App starting - attempting to update games...")
    update_games_on_startup()
    # Check for auto-save on startup
    auto_save_completed_week()
else:
    logger.info("Testing mode - skipping game update")

# ROUTES

@app.route('/')
def index():
    return render_template('interface.html', participants=PARTICIPANTS)
@app.route('/api/should-clear-picks')
def should_clear_picks():
    """Check if picks should be cleared for new week."""
    try:
        week_info = get_current_nfl_week()
        should_clear = week_info['is_tuesday_or_later'] and week_info['current_week'] > 1
        
        return jsonify({
            'should_clear': should_clear,
            'current_week': week_info['current_week'],
            'is_tuesday_or_later': week_info['is_tuesday_or_later']
        })
    except Exception as e:
        logger.error(f"Error checking if should clear picks: {e}")
        return jsonify({'should_clear': False}), 500
@app.route('/api/games')
def get_games():
    """API endpoint to get current week's games."""
    try:
        games = load_games()
        logger.info(f"Returning {len(games)} games via API")
        return jsonify(games)
    except Exception as e:
        logger.error(f"Error in get_games: {e}")
        return jsonify({'error': 'Failed to load games', 'details': str(e)}), 500

@app.route('/api/games/refresh', methods=['POST'])
def refresh_games():
    """Force refresh games from API."""
    try:
        logger.info("Manual refresh requested")
        update_games_on_startup()
        games = load_games()
        
        return jsonify(games)
    except Exception as e:
        logger.error(f"Error refreshing games: {e}")
        return jsonify({
            'status': 'error', 
            'message': str(e),
            'traceback': traceback.format_exc() if app.debug else None
        }), 500

@app.route('/api/health')
def health_check():
    """Health check endpoint for Railway."""
    try:
        games = load_games()
        return jsonify({
            'status': 'healthy',
            'games_count': len(games),
            'api_key_set': bool(os.environ.get('ODDS_API_KEY')),
            'files_exist': {
                'games': os.path.exists(GAMES_FILE),
                'picks': os.path.exists(PICKS_FILE),
                'results': os.path.exists(RESULTS_FILE),
                'season': os.path.exists(SEASON_FILE)
            }
        })
    except Exception as e:
        return jsonify({
            'status': 'unhealthy',
            'error': str(e)
        }), 500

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

# NEW SEASON MANAGEMENT ENDPOINTS

@app.route('/api/season-data')
def get_season_data():
    """Get complete season data with cumulative totals."""
    try:
        season_data = load_season_data()
        return jsonify(season_data)
    except Exception as e:
        logger.error(f"Error getting season data: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/season-data/week/<int:week_num>')
def get_week_data(week_num):
    """Get specific week data for editing."""
    try:
        season_data = load_season_data()
        week_data = season_data.get('weeks', {}).get(str(week_num))
        
        if not week_data:
            # Create empty week structure with 16 blank games
            week_data = {
                'week': week_num,
                'games': [create_blank_game(i) for i in range(16)],
                'completed': False,
                'savedAt': None
            }
            
        return jsonify(week_data)
    except Exception as e:
        logger.error(f"Error getting week {week_num} data: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/season-data/week/<int:week_num>', methods=['POST'])
def save_week_data_season(week_num):
    """Save week data and update cumulative totals."""
    try:
        data = request.json
        week_games = data.get('games', [])
        
        # Load existing season data
        season_data = load_season_data()
        
        # Update week data
        if 'weeks' not in season_data:
            season_data['weeks'] = {}
            
        season_data['weeks'][str(week_num)] = {
            'week': week_num,
            'games': week_games,
            'completed': True,
            'savedAt': datetime.now().isoformat()
        }
        
        # Recalculate cumulative totals
        season_data['cumulativeTotals'] = calculate_cumulative_totals(season_data['weeks'])
        
        # Save season data
        save_season_data(season_data)
        
        logger.info(f"Saved week {week_num} with {len(week_games)} games")
        return jsonify({'status': 'success', 'data': season_data})
        
    except Exception as e:
        logger.error(f"Error saving week {week_num}: {e}")
        return jsonify({'error': str(e)}), 500

def create_blank_game(index):
    """Create a blank game structure for manual entry."""
    return {
        'id': f'manual_game_{index + 1}',
        'away_team': '',
        'home_team': '',
        'date': '',
        'winner': '',
        'Jarrett': {'team': '', 'confidence': ''},
        'Connor': {'team': '', 'confidence': ''},
        'Dad': {'team': '', 'confidence': ''}
    }

@app.route('/api/current-week-info')
def get_current_week_info():
    """Get current NFL week information."""
    try:
        week_info = get_current_nfl_week()
        return jsonify(week_info)
    except Exception as e:
        logger.error(f"Error getting week info: {e}")
        return jsonify({'error': str(e)}), 500

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    logger.info(f"Starting Flask app on port {port}")
    app.run(host='0.0.0.0', port=port)