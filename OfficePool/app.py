# app.py - Enhanced with better error handling for Railway deployment
from flask import Flask, render_template, jsonify, request
import os
import json
import logging
from nfl import NFLAPIClient
from datetime import datetime, timedelta
import threading
import traceback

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
def get_nfl_week_info():
    """
    Calculate current NFL week and determine which week's data to show.
    Returns info about current picking week and results viewing week.
    """
    from datetime import datetime, timedelta
    
    # NFL 2024 season started September 5, 2024 (Thursday)
    season_start = datetime(2024, 9, 5)  # Week 1 Thursday
    now = datetime.now()
    
    # Calculate days since season start
    days_since_start = (now - season_start).days
    
    # NFL weeks run Thursday to Wednesday
    # Week 1: Sept 5-11, Week 2: Sept 12-18, Week 3: Sept 19-25, etc.
    current_week = (days_since_start // 7) + 1
    
    # Determine what day of the NFL week we're in (0=Thursday, 6=Wednesday)
    # Thursday is the start of each NFL week
    week_start = season_start + timedelta(weeks=current_week-1)
    days_into_week = (now - week_start).days
    
    if days_into_week < 0:  # Before season starts
        picking_week = 1
        results_week = None
    elif days_into_week <= 2:  # Thursday, Friday, Saturday - early in week
        # Show current week for picking, previous week for results
        picking_week = current_week
        results_week = current_week - 1 if current_week > 1 else None
    else:  # Sunday onwards - games starting/completed
        # Show next week for picking, current week for results  
        picking_week = current_week + 1
        results_week = current_week
    
    return {
        'current_nfl_week': current_week,
        'picking_week': picking_week,
        'results_week': results_week,
        'days_into_week': days_into_week,
        'season_week': current_week
    }
def get_week_date_range(week_number):
    """Get the date range for a specific NFL week."""
    season_start = datetime(2024, 9, 5)  # Week 1 Thursday
    
    # Calculate the start of the requested week
    week_start = season_start + timedelta(weeks=week_number-1)
    week_end = week_start + timedelta(days=6)
    
    return week_start, week_end
def save_week_picks_automatically(week_number):
    """Automatically save picks for a completed week."""
    try:
        # Check if this week's data already exists
        week_file = get_week_file_path(week_number)
        if os.path.exists(week_file):
            return True  # Already saved
        
        # Get the games and picks for this specific week
        week_start, week_end = get_week_date_range(week_number)
        
        # Load current games and filter for this week
        all_games = load_games()
        week_games = []
        
        for game in all_games:
            # Handle both string and datetime formats for game commence time
            if isinstance(game['Commence Time'], str):
                game_time = datetime.fromisoformat(game['Commence Time'].replace('Z', '+00:00'))
            else:
                game_time = game['Commence Time']
            
            # Ensure game_time is timezone-aware
            if game_time.tzinfo is None:
                # If naive, assume it's UTC
                from dateutil import tz
                game_time = game_time.replace(tzinfo=tz.tzutc())
            
            # Convert week boundaries to timezone-aware for comparison
            if week_start.tzinfo is None:
                chicago_tz = tz.gettz("America/Chicago")
                week_start = week_start.replace(tzinfo=chicago_tz)
                week_end = week_end.replace(tzinfo=chicago_tz)
            
            # Convert game_time to same timezone as week boundaries
            game_time = game_time.astimezone(week_start.tzinfo)
            
            if week_start <= game_time <= week_end:
                week_games.append(game)
        
        if not week_games:
            logger.info(f"No games found for week {week_number}")
            return False  # No games for this week
        
        # Get picks and results
        picks = load_picks()
        results = load_results()
        
        # Calculate team picks for this week
        team_picks = calculate_team_picks(week_games, picks)
        
        # Calculate scores
        scores = calculate_week_scores(week_games, picks, results, team_picks)
        
        # Save week data
        week_data = {
            'week': week_number,
            'games': week_games,
            'picks': picks,
            'results': results,
            'teamPicks': team_picks,
            'scores': scores,
            'autoSavedAt': datetime.now().isoformat(),
            'weekDateRange': {
                'start': week_start.isoformat(),
                'end': week_end.isoformat()
            }
        }
        
        return save_week_history(week_number, week_data)
        
    except Exception as e:
        logger.error(f"Error auto-saving week {week_number}: {e}")
        return False
@app.route('/api/week-info')
def get_week_info():
    """Get current week information for frontend."""
    try:
        week_info = get_nfl_week_info()
        
        # Auto-save previous weeks if needed
        if week_info['results_week']:
            save_week_picks_automatically(week_info['results_week'])
        
        # Get list of available weeks
        available_weeks = []
        current_week = week_info['current_nfl_week']
        
        for week in range(1, current_week + 1):
            week_file = get_week_file_path(week)
            available_weeks.append({
                'week': week,
                'hasData': os.path.exists(week_file) or week == week_info['results_week']
            })
        
        week_info['available_weeks'] = available_weeks
        return jsonify(week_info)
        
    except Exception as e:
        logger.error(f"Error getting week info: {e}")
        return jsonify({'error': str(e)}), 500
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
                return json.load(f)
        except (IOError, json.JSONDecodeError) as e:
            logger.error(f"Error loading {PICKS_FILE}: {e}")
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
            logger.error(f"Error loading {RESULTS_FILE}: {e}")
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
            logger.error(f"Error loading week {week_num}: {e}")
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
        logger.error(f"Error saving week {week_num}: {e}")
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
    """Fetch latest game data on startup with enhanced error handling."""
    try:
        logger.info("Starting game update process...")
        
        # Get API key from environment variable first, fall back to hardcoded
        api_key = os.environ.get('ODDS_API_KEY', "49443bdef32b9d521170da50423e18de")
        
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
        # Check if 'Commence Time' column contains datetime objects or strings
        if 'Commence Time' in games_df.columns:
            # Only convert if it's actually datetime objects, not strings
            if not games_df.empty and hasattr(games_df['Commence Time'].iloc[0], 'isoformat'):
                games_df['Commence Time'] = games_df['Commence Time'].apply(
                    lambda x: x.isoformat() if hasattr(x, 'isoformat') else str(x)
                )
            # If it's already strings, leave them as is
        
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
else:
    logger.info("Testing mode - skipping game update")

@app.route('/')
def index():
    return render_template('interface.html', participants=PARTICIPANTS)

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
        
        # Return games array directly to match frontend expectations
        return jsonify(games)
    except Exception as e:
        logger.error(f"Error refreshing games: {e}")
        logger.error(f"Full traceback: {traceback.format_exc()}")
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
                'results': os.path.exists(RESULTS_FILE)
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
    """Get historical data for a specific week with auto-generation."""
    # Try to load existing week data
    week_data = load_week_history(week_num)
    
    if not week_data:
        # Try to auto-generate week data
        if save_week_picks_automatically(week_num):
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
        logger.error(f"Error finalizing week {week_num}: {e}")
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

@app.route('/api/current-week-data')
def get_current_week_data():
    """Get current week data formatted for results view."""
    try:
        games = load_games()
        picks = load_picks()
        results = load_results()
        
        # Calculate team picks for current week
        team_picks = calculate_team_picks(games, picks) if games else {}
        
        current_week_data = {
            'games': games,
            'picks': picks,
            'results': results,
            'teamPicks': team_picks,
            'week': 'current'
        }
        
        return jsonify(current_week_data)
    except Exception as e:
        logger.error(f"Error getting current week data: {e}")
        return jsonify({'error': str(e)}), 500

def getCurrentWeekData():
    """Get current week data in the format expected by results view."""
    games = load_games()
    picks = load_picks()
    results = load_results()
    
    # Calculate team picks for current week
    team_picks = calculate_team_picks(games, picks) if games else {}
    
    return {
        'games': games,
        'picks': picks,
        'results': results,
        'teamPicks': team_picks
    }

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
        logger.error(f"Error saving override: {e}")
        return jsonify({'status': 'error', 'message': str(e)}), 500
@app.route('/api/backfill-week/<int:week_num>', methods=['POST'])
def backfill_week_data(week_num):
    """Backfill games and allow manual entry of picks for historical weeks."""
    try:
        logger.info(f"Backfilling week {week_num} data")
        
        # Get API key and create client
        api_key = os.environ.get('ODDS_API_KEY', "49443bdef32b9d521170da50423e18de")
        if not api_key:
            return jsonify({'status': 'error', 'message': 'No API key available'}), 500
        
        # Create NFL client to get historical games
        from nfl import NFLAPIClient
        client = NFLAPIClient(api_key)
        
        # Get week date range
        week_start, week_end = get_week_date_range(week_num)
        logger.info(f"Getting games for week {week_num}: {week_start} to {week_end}")
        
        # Get all available games from API
        games_df = client.scrape()
        if games_df is None or games_df.empty:
            return jsonify({'status': 'error', 'message': 'No games available from API'}), 500
        
        # Filter games to specific week
        week_games = []
        all_games = games_df.to_dict('records')
        
        for game in all_games:
            game_time = datetime.fromisoformat(game['Commence Time'].replace('Z', '+00:00'))
            
            # Convert to Chicago timezone for comparison
            from dateutil import tz
            chicago_tz = tz.gettz("America/Chicago")
            game_time = game_time.astimezone(chicago_tz)
            
            # Make week boundaries timezone-aware
            if week_start.tzinfo is None:
                week_start = week_start.replace(tzinfo=chicago_tz)
                week_end = week_end.replace(tzinfo=chicago_tz)
            
            if week_start <= game_time <= week_end:
                week_games.append(game)
        
        if not week_games:
            return jsonify({'status': 'error', 'message': f'No games found for week {week_num}'}), 404
        
        logger.info(f"Found {len(week_games)} games for week {week_num}")
        
        # Create empty picks and results structure for manual entry
        empty_picks = {participant: {} for participant in PARTICIPANTS}
        empty_results = {}
        
        # Initialize team picks
        team_picks = {}
        
        week_data = {
            'week': week_num,
            'games': week_games,
            'picks': empty_picks,
            'results': empty_results,
            'teamPicks': team_picks,
            'scores': {participant: 0 for participant in PARTICIPANTS + ['Team']},
            'backfilledAt': datetime.now().isoformat(),
            'weekDateRange': {
                'start': week_start.isoformat(),
                'end': week_end.isoformat()
            }
        }
        
        # Save the backfilled week data
        success = save_week_history(week_num, week_data)
        
        if success:
            return jsonify({'status': 'success', 'data': week_data, 'gamesCount': len(week_games)})
        else:
            return jsonify({'status': 'error', 'message': 'Failed to save week data'}), 500
            
    except Exception as e:
        logger.error(f"Error backfilling week {week_num}: {e}")
        logger.error(f"Full traceback: {traceback.format_exc()}")
        return jsonify({'status': 'error', 'message': str(e)}), 500

@app.route('/api/save-week-picks/<int:week_num>', methods=['POST'])
def save_week_picks(week_num):
    """Save manually entered picks for a historical week."""
    try:
        data = request.json
        week_data = data.get('weekData')
        
        if not week_data:
            return jsonify({'status': 'error', 'message': 'No week data provided'}), 400
        
        # Recalculate team picks based on individual picks
        if week_data.get('games') and week_data.get('picks'):
            week_data['teamPicks'] = calculate_team_picks(week_data['games'], week_data['picks'])
            week_data['scores'] = calculate_week_scores(
                week_data['games'], 
                week_data['picks'], 
                week_data['results'], 
                week_data['teamPicks']
            )
        
        # Add save timestamp
        week_data['savedAt'] = datetime.now().isoformat()
        
        success = save_week_history(week_num, week_data)
        
        if success:
            logger.info(f"Successfully saved picks for week {week_num}")
            return jsonify({'status': 'success', 'data': week_data})
        else:
            return jsonify({'status': 'error', 'message': 'Failed to save week picks'}), 500
            
    except Exception as e:
        logger.error(f"Error saving week {week_num} picks: {e}")
        return jsonify({'status': 'error', 'message': str(e)}), 500
if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    logger.info(f"Starting Flask app on port {port}")
    app.run(host='0.0.0.0', port=port)