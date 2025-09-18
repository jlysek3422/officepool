import mysql.connector
from mysql.connector import Error
from typing import Dict

def get_coach_stats(db_config: Dict):
    """
    Connects to the MySQL database and retrieves the latest first-possession stats for each coach.
    """
    try:
        conn = mysql.connector.connect(**db_config)
        cursor = conn.cursor(dictionary=True)
        print("✅ Successfully connected to MySQL database.")

        # This query selects the most recent stats for each coach by finding the max season and week.
        query = """
            SELECT
                t1.coach_name,
                t1.games_played,
                t1.got_ball_first_count,
                t1.get_ball_first_prob
            FROM
                coach_first_possession AS t1
            JOIN (
                SELECT
                    coach_name,
                    MAX(season) AS max_season,
                    MAX(week) AS max_week
                FROM
                    coach_first_possession
                GROUP BY
                    coach_name
            ) AS t2
            ON t1.coach_name = t2.coach_name AND t1.season = t2.max_season AND t1.week = t2.max_week
            WHERE
                t1.games_played >= 10
            ORDER BY
                t1.get_ball_first_prob DESC;
        """
        
        cursor.execute(query)
        results = cursor.fetchall()
        
        if results:
            print("\n--- Current FBS Coach First-Possession Statistics ---")
            print("{:<30} | {:<15} | {:<15}".format("Coach Name", "Games Played", "Receive %"))
            print("-" * 65)
            for row in results:
                receive_percentage = row['get_ball_first_prob'] * 100 if row['get_ball_first_prob'] is not None else 50
                print("{:<30} | {:<15} | {:<15.2f}".format(row['coach_name'], row['games_played'], receive_percentage))
            print("-" * 65)
        else:
            print("No data found in the `coach_first_possession` table. Please run `coach.py` first.")

    except Error as e:
        print(f"❌ Error while connecting to or querying MySQL: {e}")
    finally:
        if 'conn' in locals() and conn.is_connected():
            cursor.close()
            conn.close()
            print("Database connection closed.")

if __name__ == "__main__":
    db_config = {
        'host': '127.0.0.1',
        'port': 3306,
        'user': 'root',
        'password': '',
        'database': 'cfb'
    }
    
    get_coach_stats(db_config)