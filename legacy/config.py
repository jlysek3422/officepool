# config.py
import os

# Participants in your pool
PARTICIPANTS = ['Jarrett', 'Connor', 'Dad']

# Email configuration (optional)
EMAIL_CONFIG = {
    'enabled': False,  # Set to True to enable email sending
    'smtp_server': 'smtp.gmail.com',
    'smtp_port': 587,
    'sender_email': 'lysek.jarrett@gmail.com',
    # password removed from this archive; rotate the Google account anyway
    'sender_password': '',
    'recipients': [
        'lysek.jarrett@email.com',
        'kirkflysek@gmail.com', 
        'connorlysek@gmail.com'
    ]
}

# File paths
DATA_DIR = 'nfl_pool_data'
SEASON_STATS_FILE = os.path.join(DATA_DIR, 'season_stats.json')

# Team pick strategy
TEAM_STRATEGY = 'majority'  # Options: 'majority', 'weighted'

# Create data directory if it doesn't exist
os.makedirs(DATA_DIR, exist_ok=True)