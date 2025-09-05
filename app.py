# app.py - Simplified Flask backend for NFL Office Pool
from flask import Flask, render_template, request, jsonify, send_from_directory
import json
import os
from datetime import datetime

app = Flask(__name__)
app.config['SECRET_KEY'] = 'your-secret-key-here'

# Participants in your pool
PARTICIPANTS = ['Jarrett', 'Connor', 'Dad']

# Data storage
DATA_DIR = 'data'
PICKS_FILE = os.path.join(DATA_DIR, 'current_picks.json')
GAMES_FILE = os.path.join(DATA_DIR, 'current_games.json')
RESULTS_FILE = os.path.join(DATA_DIR, 'results.json')

# Ensure data directory exists
os.makedirs(DATA_DIR, exist_ok=True)

# Sample games data (you can update this manually each week)
SAMPLE_GAMES = [
    {"id": 1, "away": "Cowboys", "home": "Eagles", "awayProb": "68.9%", "homeProb": "31.1%", "date": "Sunday 9/8"},
    {"id": 2, "away": "Chiefs", "home": "Chargers", "awayProb": "39.2%", "homeProb": "60.8%", "date": "Sunday 9/8"},
    {"id": 3, "away": "Bengals", "home": "Browns", "awayProb": "60.0%", "homeProb": "40.0%", "date": "Sunday 9/8"},
    {"id": 4, "away": "Giants", "home": "Commanders", "awayProb": "50.0%", "homeProb": "50.0%", "date": "Sunday 9/8"},
    {"id": 5, "away": "Cardinals", "home": "Saints", "awayProb": "57.1%", "homeProb": "42.9%", "date": "Sunday 9/8"},
    {"id": 6, "away": "Steelers", "home": "Jets", "awayProb": "60.9%", "homeProb": "39.1%", "date": "Sunday 9/8"},
    {"id": 7, "away": "Buccaneers", "home": "Falcons", "awayProb": "50.0%", "homeProb": "50.0%", "date": "Sunday 9/8"},
    {"id": 8, "away": "Dolphins", "home": "Colts", "awayProb": "37.9%", "homeProb": "62.1%", "date": "Sunday 9/8"},
    {"id": 9, "away": "Panthers", "home": "Jaguars", "awayProb": "41.7%", "homeProb": "58.3%", "date": "Sunday 9/8"},
    {"id": 10, "away": "Raiders", "home": "Patriots", "awayProb": "40.9%", "homeProb": "59.1%", "date": "Sunday 9/8"},
    {"id": 11, "away": "Titans", "home": "Broncos", "awayProb": "64.2%", "homeProb": "35.8%", "date": "Sunday 9/8"},
    {"id": 12, "away": "49ers", "home": "Seahawks", "awayProb": "45.6%", "homeProb": "54.4%", "date": "Sunday 9/8"},
    {"id": 13, "away": "Lions", "home": "Packers", "awayProb": "55.5%", "homeProb": "44.5%", "date": "Sunday 9/8"},
    {"id": 14, "away": "Texans", "home": "Rams", "awayProb": "48.5%", "homeProb": "51.5%", "date": "Sunday 9/8"},
    {"id": 15, "away": "Ravens", "home": "Bills", "awayProb": "51.9%", "homeProb": "48.1%", "date": "Sunday 9/8"},
    {"id": 16, "away": "Vikings", "home": "Bears", "awayProb": "52.0%", "homeProb": "48.0%", "date": "Sunday 9/8"}
]

@app.route('/')
def index():
    """Serve the main picks interface"""
    return send_from_directory('.', 'interface.html')

@app.route('/api/games')
def get_games():
    """Get current week's games"""
    try:
        # Try to load existing games first
        if os.path.exists(GAMES_FILE):
            with open(GAMES_FILE, 'r') as f:
                games_data = json.load(f)
                return jsonify(games_data)
        
        # If no cached games, use sample data
        games_data = {
            'week': 1,
            'scraped_at': datetime.now().isoformat(),
            'games': SAMPLE_GAMES
        }
        
        # Cache the sample games
        with open(GAMES_FILE, 'w') as f:
            json.dump(games_data, f, indent=2)
        
        return jsonify(games_data)
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/update-games', methods=['POST'])
def update_games():
    """Manually update games data"""
    try:
        data = request.json
        
        if 'games' not in data:
            return jsonify({'error': 'No games data provided'}), 400
        
        games_data = {
            'week': data.get('week', 1),
            'updated_at': datetime.now().isoformat(),
            'games': data['games']
        }
        
        with open(GAMES_FILE, 'w') as f:
            json.dump(games_data, f, indent=2)
        
        return jsonify({'success': True, 'message': 'Games updated successfully'})
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/picks', methods=['GET', 'POST'])
def handle_picks():
    """Get or save picks"""
    
    if request.method == 'GET':
        # Return current picks
        if os.path.exists(PICKS_FILE):
            with open(PICKS_FILE, 'r') as f:
                return jsonify(json.load(f))
        return jsonify({'picks': {player: {} for player in PARTICIPANTS}})
    
    elif request.method == 'POST':
        # Save picks
        try:
            data = request.json
            
            # Validate data
            if 'picks' not in data:
                return jsonify({'error': 'No picks data provided'}), 400
            
            # Add metadata
            submission = {
                'week': data.get('week', 1),
                'submitted_at': datetime.now().isoformat(),
                'picks': data['picks'],
                'games': data.get('games', [])
            }
            
            # Save to file
            with open(PICKS_FILE, 'w') as f:
                json.dump(submission, f, indent=2)
            
            return jsonify({'success': True, 'message': 'Picks saved successfully'})
        
        except Exception as e:
            return jsonify({'error': str(e)}), 500

@app.route('/api/results', methods=['GET', 'POST'])
def handle_results():
    """Get or save game results"""
    
    if request.method == 'GET':
        # Return current results
        if os.path.exists(RESULTS_FILE):
            with open(RESULTS_FILE, 'r') as f:
                return jsonify(json.load(f))
        return jsonify({'results': {}})
    
    elif request.method == 'POST':
        # Save results
        try:
            data = request.json
            
            # Add metadata
            results_data = {
                'week': data.get('week', 1),
                'updated_at': datetime.now().isoformat(),
                'results': data.get('results', {}),
                'scores': data.get('scores', {})
            }
            
            # Save to file
            with open(RESULTS_FILE, 'w') as f:
                json.dump(results_data, f, indent=2)
            
            return jsonify({'success': True, 'message': 'Results saved successfully'})
        
        except Exception as e:
            return jsonify({'error': str(e)}), 500

@app.route('/api/status')
def get_status():
    """Get current status of picks and processing"""
    try:
        status = {
            'week': 1,
            'participants': PARTICIPANTS,
            'games_available': os.path.exists(GAMES_FILE),
            'picks_submitted': os.path.exists(PICKS_FILE),
            'results_available': os.path.exists(RESULTS_FILE),
            'last_updated': None
        }
        
        if os.path.exists(PICKS_FILE):
            with open(PICKS_FILE, 'r') as f:
                picks_data = json.load(f)
                status['last_updated'] = picks_data.get('submitted_at')
                
                # Calculate completion status
                completion = {}
                for participant in PARTICIPANTS:
                    participant_picks = picks_data['picks'].get(participant, {})
                    total_picks = len([p for p in participant_picks.values() if p.get('team')])
                    total_confidence = len([p for p in participant_picks.values() if p.get('confidence')])
                    completion[participant] = {
                        'picks': total_picks,
                        'confidence': total_confidence,
                        'complete': total_picks > 0 and total_picks == total_confidence
                    }
                status['completion'] = completion
        
        return jsonify(status)
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/admin')
def admin():
    """Simple admin interface"""
    return '''
    <!DOCTYPE html>
    <html>
    <head>
        <title>NFL Pool Admin</title>
        <style>
            body { font-family: Arial, sans-serif; padding: 20px; background: #f5f5f5; }
            .container { max-width: 800px; margin: 0 auto; background: white; padding: 30px; border-radius: 10px; }
            .btn { padding: 12px 24px; margin: 8px; background: #007bff; color: white; border: none; border-radius: 6px; cursor: pointer; }
            .status { background: #f8f9fa; padding: 20px; border-radius: 8px; margin: 15px 0; }
            pre { background: #f8f9fa; padding: 15px; border-radius: 6px; overflow-x: auto; }
        </style>
    </head>
    <body>
        <div class="container">
            <h1>NFL Office Pool Admin</h1>
            <div class="status" id="status"></div>
            <button class="btn" onclick="loadStatus()">Refresh Status</button>
            <button class="btn" onclick="viewPicks()">View All Picks</button>
            <button class="btn" onclick="viewResults()">View Results</button>
            <div id="data-display"></div>
        </div>
        
        <script>
            async function loadStatus() {
                try {
                    const response = await fetch('/api/status');
                    const status = await response.json();
                    document.getElementById('status').innerHTML = '<pre>' + JSON.stringify(status, null, 2) + '</pre>';
                } catch (error) {
                    document.getElementById('status').innerHTML = 'Error: ' + error.message;
                }
            }
            
            async function viewPicks() {
                try {
                    const response = await fetch('/api/picks');
                    const picks = await response.json();
                    document.getElementById('data-display').innerHTML = '<h3>Current Picks:</h3><pre>' + JSON.stringify(picks, null, 2) + '</pre>';
                } catch (error) {
                    document.getElementById('data-display').innerHTML = 'Error: ' + error.message;
                }
            }
            
            async function viewResults() {
                try {
                    const response = await fetch('/api/results');
                    const results = await response.json();
                    document.getElementById('data-display').innerHTML = '<h3>Current Results:</h3><pre>' + JSON.stringify(results, null, 2) + '</pre>';
                } catch (error) {
                    document.getElementById('data-display').innerHTML = 'Error: ' + error.message;
                }
            }
            
            loadStatus();
        </script>
    </body>
    </html>
    '''

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    print(f"Starting server on port {port}")
    app.run(debug=False, host='0.0.0.0', port=port)
