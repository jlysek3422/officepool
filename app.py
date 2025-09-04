# app.py - Flask backend for NFL Office Pool
from flask import Flask, render_template, request, jsonify, send_from_directory
import json
import os
from datetime import datetime
import pandas as pd

# Import your existing modules
try:
    from nfl import SimpleNFLScraper  # Import from your nfl.py file
    from processor import PicksProcessor
    from calc import get_next_game_week
    from config import PARTICIPANTS
except ImportError:
    print("Warning: Some modules not found. Using defaults.")
    PARTICIPANTS = ['Jarrett', 'Connor', 'Dad']
    def get_next_game_week():
        return 1

app = Flask(__name__)
app.config['SECRET_KEY'] = 'your-secret-key-here'

# Data storage (in production, use a proper database)
DATA_DIR = 'data'
PICKS_FILE = os.path.join(DATA_DIR, 'current_picks.json')
GAMES_FILE = os.path.join(DATA_DIR, 'current_games.json')

# Ensure data directory exists
os.makedirs(DATA_DIR, exist_ok=True)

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
        
        # If no cached games, scrape new ones
        return scrape_new_games()
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/scrape-games', methods=['POST'])
def scrape_new_games():
    """Scrape fresh games from DraftKings"""
    try:
        scraper = SimpleNFLScraper()  # Use your working scraper
        df = scraper.scrape()
        
        if df.empty:
            return jsonify({'error': 'No games found'}), 404
        
        # Convert to JSON format for frontend
        games = []
        for idx, row in df.iterrows():
            game = {
                'id': idx + 1,
                'away': row['Away Team'],
                'home': row['Home Team'],
                'awayProb': row['Win Prob Away'],
                'homeProb': row['Win Prob Home'],
                'date': row['Date']
            }
            games.append(game)
        
        # Cache games
        games_data = {
            'week': get_next_game_week(),
            'scraped_at': datetime.now().isoformat(),
            'games': games
        }
        
        with open(GAMES_FILE, 'w') as f:
            json.dump(games_data, f, indent=2)
        
        return jsonify(games_data)
    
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
                'week': get_next_game_week(),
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

@app.route('/api/process-picks', methods=['POST'])
def process_picks():
    """Process picks to create team picks"""
    try:
        # Load current picks
        if not os.path.exists(PICKS_FILE):
            return jsonify({'error': 'No picks found'}), 404
        
        with open(PICKS_FILE, 'r') as f:
            picks_data = json.load(f)
        
        # Convert to DataFrame format that processor expects
        games_data = []
        
        for game in picks_data['games']:
            game_row = {
                'Game': f"{game['away']} @ {game['home']}",
                'Date': game['date'],
                'Away Team': game['away'],
                'Home Team': game['home'],
                'Win Prob Away': game['awayProb'],
                'Win Prob Home': game['homeProb']
            }
            
            # Add picks for each participant
            for participant in PARTICIPANTS:
                participant_picks = picks_data['picks'].get(participant, {})
                game_pick = participant_picks.get(str(game['id']), {})
                
                game_row[f'{participant}_Pick'] = game_pick.get('team', '')
                game_row[f'{participant}_Confidence'] = game_pick.get('confidence', '')
            
            games_data.append(game_row)
        
        df = pd.DataFrame(games_data)
        
        # Process with your existing processor
        processor = PicksProcessor(PARTICIPANTS)
        
        # Validate picks
        errors = processor.validate_picks(df)
        if errors:
            return jsonify({'error': 'Validation failed', 'details': errors}), 400
        
        # Create team picks
        team_picks_df = processor.create_team_picks(df, 'majority')
        
        # Save team picks
        week_number = get_next_game_week()
        filename = processor.save_team_picks(team_picks_df, week_number)
        
        # Generate report
        report = processor.generate_weekly_report(team_picks_df, week_number=week_number)
        
        return jsonify({
            'success': True,
            'team_picks_file': filename,
            'report': report,
            'team_picks': team_picks_df.to_dict('records')
        })
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/status')
def get_status():
    """Get current status of picks and processing"""
    try:
        status = {
            'week': get_next_game_week(),
            'participants': PARTICIPANTS,
            'games_available': os.path.exists(GAMES_FILE),
            'picks_submitted': os.path.exists(PICKS_FILE),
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
    """Admin interface for managing the pool"""
    return '''
    <!DOCTYPE html>
    <html>
    <head>
        <title>NFL Pool Admin</title>
        <style>
            body { font-family: Arial, sans-serif; padding: 20px; background: #f5f5f5; }
            .container { max-width: 800px; margin: 0 auto; background: white; padding: 30px; border-radius: 10px; box-shadow: 0 2px 10px rgba(0,0,0,0.1); }
            .btn { padding: 12px 24px; margin: 8px; background: #007bff; color: white; border: none; border-radius: 6px; cursor: pointer; font-size: 14px; }
            .btn:hover { background: #0056b3; }
            .btn.success { background: #28a745; }
            .btn.danger { background: #dc3545; }
            .status { background: #f8f9fa; padding: 20px; border-radius: 8px; margin: 15px 0; border-left: 4px solid #007bff; }
            .error { color: #dc3545; background: #f8d7da; border-color: #dc3545; }
            .success { color: #155724; background: #d4edda; border-color: #28a745; }
            pre { background: #f8f9fa; padding: 15px; border-radius: 6px; overflow-x: auto; }
            h1, h2, h3 { color: #333; }
            .stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 15px; margin: 20px 0; }
            .stat-card { background: #f8f9fa; padding: 20px; border-radius: 8px; text-align: center; }
            .stat-number { font-size: 2em; font-weight: bold; color: #007bff; }
        </style>
    </head>
    <body>
        <div class="container">
            <h1>🏈 NFL Office Pool Admin</h1>
            
            <div class="status" id="status"></div>
            
            <h3>Quick Actions:</h3>
            <button class="btn" onclick="scrapeGames()">Scrape New Games</button>
            <button class="btn success" onclick="processPicks()">Process Team Picks</button>
            <button class="btn" onclick="downloadPicks()">Download Picks JSON</button>
            <button class="btn danger" onclick="clearData()">Clear All Data</button>
            
            <div class="stats" id="stats-container"></div>
            
            <h3>System Status:</h3>
            <div id="current-status"></div>
        </div>
        
        <script>
            async function scrapeGames() {
                showStatus('Scraping games from DraftKings...', 'info');
                try {
                    const response = await fetch('/api/scrape-games', { method: 'POST' });
                    const data = await response.json();
                    if (response.ok) {
                        showStatus(`Successfully scraped ${data.games.length} games!`, 'success');
                        loadStatus();
                    } else {
                        showStatus('Error: ' + data.error, 'error');
                    }
                } catch (error) {
                    showStatus('Error: ' + error.message, 'error');
                }
            }
            
            async function processPicks() {
                showStatus('Processing team picks...', 'info');
                try {
                    const response = await fetch('/api/process-picks', { method: 'POST' });
                    const data = await response.json();
                    if (response.ok) {
                        showStatus(`Team picks processed! File: ${data.team_picks_file}`, 'success');
                        console.log('Team picks:', data.team_picks);
                        console.log('Report:', data.report);
                    } else {
                        showStatus('Error: ' + data.error, 'error');
                        if (data.details) {
                            console.error('Details:', data.details);
                        }
                    }
                } catch (error) {
                    showStatus('Error: ' + error.message, 'error');
                }
            }
            
            function downloadPicks() {
                window.open('/api/picks', '_blank');
            }
            
            async function clearData() {
                if (confirm('Are you sure you want to clear all picks and games data?')) {
                    showStatus('This feature needs to be implemented', 'error');
                }
            }
            
            function showStatus(message, type) {
                const statusDiv = document.getElementById('status');
                statusDiv.className = `status ${type}`;
                statusDiv.innerHTML = message;
            }
            
            async function loadStatus() {
                try {
                    const response = await fetch('/api/status');
                    const status = await response.json();
                    
                    // Update stats
                    const statsContainer = document.getElementById('stats-container');
                    let completionStats = '';
                    if (status.completion) {
                        Object.entries(status.completion).forEach(([player, stats]) => {
                            completionStats += `
                                <div class="stat-card">
                                    <div class="stat-number">${stats.picks}</div>
                                    <div>${player} Picks</div>
                                </div>
                            `;
                        });
                    }
                    statsContainer.innerHTML = `
                        <div class="stat-card">
                            <div class="stat-number">${status.week}</div>
                            <div>Current Week</div>
                        </div>
                        <div class="stat-card">
                            <div class="stat-number">${status.games_available ? '✅' : '❌'}</div>
                            <div>Games Available</div>
                        </div>
                        <div class="stat-card">
                            <div class="stat-number">${status.picks_submitted ? '✅' : '❌'}</div>
                            <div>Picks Submitted</div>
                        </div>
                        ${completionStats}
                    `;
                    
                    // Update detailed status
                    document.getElementById('current-status').innerHTML = `
                        <pre>${JSON.stringify(status, null, 2)}</pre>
                    `;
                } catch (error) {
                    console.error('Error loading status:', error);
                }
            }
            
            // Load status on page load
            loadStatus();
        </script>
    </body>
    </html>
    '''

if __name__ == '__main__':
    print("🏈 Starting NFL Office Pool Web Server...")
    print("📱 Main interface: http://localhost:5000")
    print("⚙️  Admin interface: http://localhost:5000/admin")
    app.run(debug=True, host='0.0.0.0', port=5000)