from flask import Flask, request, jsonify, render_template
from flask_cors import CORS
import re
from datetime import datetime, timedelta
import json
from threading import Lock
import jwt
from functools import wraps
# NLP Libraries
import nltk
from textblob import TextBlob
import string

# Download required NLTK data
try:
    nltk.data.find('tokenizers/punkt')
except LookupError:
    nltk.download('punkt')

try:
    nltk.data.find('corpora/stopwords')
except LookupError:
    nltk.download('stopwords')

app = Flask(__name__)
CORS(app)

# Database setup
import sqlite3
import os

def init_db():
    conn = sqlite3.connect('usdmp.db')
    cursor = conn.cursor()
    
    # Create tasks table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            requirement TEXT NOT NULL,
            title TEXT,
            priority TEXT DEFAULT 'MEDIUM',
            status TEXT DEFAULT 'TODO',
            deadline TEXT,
            assignee TEXT,
            created_at TEXT,
            updated_at TEXT,
            time_logged INTEGER DEFAULT 0,
            start_time TEXT,
            end_time TEXT,
            comments TEXT,
            sentiment REAL,
            entities TEXT,
            estimated_effort REAL
        )
    ''')
    
    # Update existing tasks that have start_time and end_time but time_logged=0
    cursor.execute('''
        SELECT id, start_time, end_time FROM tasks 
        WHERE start_time IS NOT NULL AND end_time IS NOT NULL AND time_logged = 0
    ''')
    rows = cursor.fetchall()
    
    for row in rows:
        task_id, start_time, end_time = row
        if start_time and end_time:
            try:
                # Handle different datetime formats
                start_time_formatted = start_time
                if start_time.endswith('Z'):
                    start_time_formatted = start_time.replace('Z', '+00:00')
                elif '+' not in start_time and start_time.count('-') <= 3 and 'T' in start_time:
                    start_time_formatted = start_time + '+00:00'
                
                end_time_formatted = end_time
                if end_time.endswith('Z'):
                    end_time_formatted = end_time.replace('Z', '+00:00')
                elif '+' not in end_time and end_time.count('-') <= 3 and 'T' in end_time:
                    end_time_formatted = end_time + '+00:00'
                
                start_time_obj = datetime.fromisoformat(start_time_formatted)
                end_time_obj = datetime.fromisoformat(end_time_formatted)
                time_diff = (end_time_obj - start_time_obj).total_seconds() / 60  # Convert to minutes
                calculated_time = int(time_diff)
                
                cursor.execute('''
                    UPDATE tasks 
                    SET time_logged = ? 
                    WHERE id = ?
                ''', (calculated_time, task_id))
                
                print(f"Updated task {task_id}: calculated time {calculated_time} minutes")
            except Exception as e:
                print(f"Error updating task {task_id}: {e}")
    
    # Create users table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            email TEXT NOT NULL,
            role TEXT DEFAULT 'Developer',
            team_id INTEGER,
            permissions TEXT,
            created_at TEXT,
            last_login TEXT,
            updated_at TEXT
        )
    ''')
    
    # Create milestones table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS milestones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT,
            target_date TEXT,
            status TEXT DEFAULT 'PLANNED',
            created_at TEXT,
            updated_at TEXT,
            tasks TEXT
        )
    ''')
    
    # Create teams table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS teams (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            description TEXT,
            created_at TEXT,
            updated_at TEXT,
            members TEXT
        )
    ''')
    
    # Create roles table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS roles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            permissions TEXT
        )
    ''')
    
    # Create audit trail table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS audit_trail (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            action TEXT NOT NULL,
            description TEXT,
            user_id INTEGER,
            timestamp TEXT
        )
    ''')
    
    conn.commit()
    conn.close()

# Initialize database
init_db()

# JWT Configuration
app.config['SECRET_KEY'] = 'usdmp_secret_key_2025'  # In production, use environment variable

# Authentication middleware
def token_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        token = None
        
        if 'Authorization' in request.headers:
            auth_header = request.headers['Authorization']
            try:
                token = auth_header.split(" ")[1]  # Bearer <token>
            except IndexError:
                return jsonify({'message': 'Token is missing!'}), 401
        
        if not token:
            return jsonify({'message': 'Token is missing!'}), 401
        
        try:
            data = jwt.decode(token, app.config['SECRET_KEY'], algorithms=["HS256"])
            current_user_id = data['user_id']
        except jwt.ExpiredSignatureError:
            return jsonify({'message': 'Token is expired!'}), 401
        except jwt.InvalidTokenError:
            return jsonify({'message': 'Token is invalid!'}), 401
        
        return f(current_user_id, *args, **kwargs)
    return decorated

# Initialize default data in database if empty
def initialize_default_data():
    conn = sqlite3.connect('usdmp.db')
    cursor = conn.cursor()
    
    # Check if users table is empty
    cursor.execute('SELECT COUNT(*) FROM users')
    if cursor.fetchone()[0] == 0:
        # Insert default admin user
        cursor.execute('''
            INSERT INTO users (username, password, email, role, created_at, last_login, permissions)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (
            'admin', 'admin123', 'admin@usdmp.com', 'Admin', 
            '2024-01-01T00:00:00Z', '2024-01-01T00:00:00Z',
            json.dumps(["read", "write", "delete", "admin"])
        ))
        
        # Insert default team
        cursor.execute('''
            INSERT INTO teams (name, description, created_at, members)
            VALUES (?, ?, ?, ?)
        ''', (
            'Administrators', 
            'System administrators with full access', 
            '2024-01-01T00:00:00Z',
            json.dumps([1])
        ))
        
        # Insert default roles
        cursor.execute('''
            INSERT INTO roles (name, permissions)
            VALUES (?, ?), (?, ?), (?, ?)
        ''', (
            'Admin', json.dumps(["read", "write", "delete", "admin"]),
            'Developer', json.dumps(["read", "write"]),
            'Viewer', json.dumps(["read"])
        ))
        
    conn.commit()
    conn.close()

# Initialize default data
initialize_default_data()

# Priority keywords for NLP
HIGH_PRIORITY_KEYWORDS = ['urgent', 'high priority', 'critical', 'asap', 'important', 'must have', 'crucial', 'vital']
MEDIUM_PRIORITY_KEYWORDS = ['medium priority', 'normal', 'standard', 'regular']
LOW_PRIORITY_KEYWORDS = ['low priority', 'optional', 'nice to have', 'minor']

def analyze_priority(requirement_text):
    """
    Analyze the requirement text to determine priority based on keywords
    """
    text_lower = requirement_text.lower()
    
    # Check for high priority keywords
    for keyword in HIGH_PRIORITY_KEYWORDS:
        if keyword in text_lower:
            return 'HIGH'
    
    # Check for medium priority keywords
    for keyword in MEDIUM_PRIORITY_KEYWORDS:
        if keyword in text_lower:
            return 'MEDIUM'
    
    # Check for low priority keywords
    for keyword in LOW_PRIORITY_KEYWORDS:
        if keyword in text_lower:
            return 'LOW'
    
    # Default to medium if no specific keywords found
    return 'MEDIUM'


def analyze_sentiment(text):
    """
    Analyze sentiment of the given text using TextBlob
    Returns: sentiment score between -1 (negative) and 1 (positive)
    """
    blob = TextBlob(text)
    return blob.sentiment.polarity


def extract_entities(text):
    """
    Extract named entities from text using simple pattern matching
    Returns: dictionary with various entity types
    """
    # Extract email addresses
    email_pattern = r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b'
    emails = re.findall(email_pattern, text)
    
    # Extract phone numbers
    phone_pattern = r'\b\d{3}[-.]?\d{3}[-.]?\d{4}\b'
    phones = re.findall(phone_pattern, text)
    
    # Extract URLs
    url_pattern = r'http[s]?://(?:[a-zA-Z]|[0-9]|[$-_@.&+]|[!*\(\),]|(?:%[0-9a-fA-F][0-9a-fA-F]))+'
    urls = re.findall(url_pattern, text)
    
    # Extract capitalized words (potential proper nouns)
    capitalized_words = re.findall(r'\b[A-Z][a-z]+(?:[A-Z][a-z]*)*\b', text)
    
    entities = {
        'emails': emails,
        'phones': phones,
        'urls': urls,
        'names': [word for word in capitalized_words if word not in ['The', 'A', 'An', 'And', 'Or', 'But', 'In', 'On', 'At', 'To', 'For', 'Of', 'With', 'By']],
        'organizations': []  # Could be expanded with more sophisticated NER
    }
    
    return entities


def estimate_effort(requirement_text):
    """
    Estimate effort based on text complexity and keywords
    Returns: estimated effort in hours
    """
    # Base effort
    effort = 2.0
    
    # Adjust based on text length
    word_count = len(requirement_text.split())
    if word_count > 50:
        effort += word_count * 0.05  # More complex requirements take more time
    
    # Adjust based on complexity keywords
    complexity_keywords = ['complex', 'complicated', 'advanced', 'sophisticated', 'integrated', 'multiple']
    text_lower = requirement_text.lower()
    for keyword in complexity_keywords:
        if keyword in text_lower:
            effort *= 1.5
    
    # Adjust based on priority
    priority = analyze_priority(requirement_text)
    if priority == 'HIGH':
        effort *= 1.2  # High priority tasks might need more attention
    elif priority == 'LOW':
        effort *= 0.8  # Low priority tasks might be simpler
    
    return round(effort, 2)

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/api/tasks', methods=['GET'])
def get_tasks():
    """Get all tasks"""
    try:
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM tasks ORDER BY created_at DESC')
        rows = cursor.fetchall()
        
        tasks = []
        for row in rows:
            task = {
                'id': row[0],
                'requirement': row[1],
                'title': row[2],
                'priority': row[3],
                'status': row[4],
                'deadline': row[5],
                'assignee': row[6],
                'createdAt': row[7],
                'updatedAt': row[8],
                'timeLogged': row[9],
                'startTime': row[10],
                'endTime': row[11],
                'comments': json.loads(row[12]) if row[12] else [],
                'sentiment': row[13],
                'entities': json.loads(row[14]) if row[14] else {},
                'estimatedEffort': row[15]
            }
            tasks.append(task)
        
        conn.close()
        return jsonify(tasks), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500

def extract_deadline_and_assignee(requirement_text):
    """Extract deadline and assignee from requirement text"""
    import re
    
    # Extract deadline (look for date patterns)
    deadline = None
    date_patterns = [
        r'due (\w+ \d{1,2}(?:st|nd|rd|th)?,? \d{4})',  # e.g. due January 15th, 2024
        r'by (\w+ \d{1,2}(?:st|nd|rd|th)?,? \d{4})',    # e.g. by January 15th, 2024
        r'before (\w+ \d{1,2}(?:st|nd|rd|th)?,? \d{4})', # e.g. before January 15th, 2024
        r'on (\w+ \d{1,2}(?:st|nd|rd|th)?,? \d{4})',     # e.g. on January 15th, 2024
        r'due (\d{1,2}/\d{1,2}/\d{4})',                  # e.g. due 01/15/2024
        r'by (\d{1,2}/\d{1,2}/\d{4})',                  # e.g. by 01/15/2024
        r'before (\d{1,2}/\d{1,2}/\d{4})',              # e.g. before 01/15/2024
        r'on (\d{1,2}/\d{1,2}/\d{4})',                  # e.g. on 01/15/2024
        r'\b(\d{4}-\d{2}-\d{2})\b'                       # e.g. 2024-01-15
    ]
    
    for pattern in date_patterns:
        match = re.search(pattern, requirement_text, re.IGNORECASE)
        if match:
            deadline = match.group(1)
            break
    
    # Extract assignee (look for 'assigned to' or 'for' patterns)
    assignee = None
    assignee_patterns = [
        r'assigned to ([\w\s]+)',
        r'for ([\w\s]+)',
        r'to ([\w\s]+)',
        r'assign to ([\w\s]+)'
    ]
    
    for pattern in assignee_patterns:
        match = re.search(pattern, requirement_text, re.IGNORECASE)
        if match:
            assignee = match.group(1).strip()
            # Take only the first two words to avoid capturing too much text
            assignee = ' '.join(assignee.split()[:2])
            break
    
    return deadline, assignee

@app.route('/api/tasks', methods=['POST'])
def create_task():
    """Create a new task from requirement text"""
    try:
        data = request.json
        requirement_text = data.get('requirement', '')
        
        if not requirement_text:
            return jsonify({'error': 'Requirement text is required'}), 400
        
        # Analyze priority using NLP
        priority = analyze_priority(requirement_text)
        
        # Analyze sentiment
        sentiment = analyze_sentiment(requirement_text)
        
        # Extract entities
        entities = extract_entities(requirement_text)
        
        # Estimate effort
        estimatedEffort = estimate_effort(requirement_text)
        
        # Extract deadline and assignee using enhanced NLP
        deadline, assignee = extract_deadline_and_assignee(requirement_text)
        
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        created_at = datetime.now().isoformat()
        updated_at = created_at
        
        cursor.execute('''
            INSERT INTO tasks (
                requirement, title, priority, status, deadline, assignee,
                created_at, updated_at, time_logged, start_time, end_time,
                comments, sentiment, entities, estimated_effort
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            requirement_text,
            requirement_text[:50] + "..." if len(requirement_text) > 50 else requirement_text,
            priority,
            'TODO',  # Default status
            deadline,
            assignee,
            created_at,
            updated_at,
            0,  # Time logged in minutes
            None,  # When task moves to IN_PROGRESS
            None,  # When task moves to DONE
            json.dumps([]),  # Comments on the task
            sentiment,  # Sentiment analysis score
            json.dumps(entities),  # Extracted entities
            estimatedEffort  # Estimated effort in hours
        ))
        
        task_id = cursor.lastrowid
        conn.commit()
        conn.close()
        
        task = {
            'id': task_id,
            'requirement': requirement_text,
            'title': requirement_text[:50] + "..." if len(requirement_text) > 50 else requirement_text,
            'priority': priority,
            'status': 'TODO',  # Default status
            'deadline': deadline,
            'assignee': assignee,
            'createdAt': created_at,
            'updatedAt': updated_at,
            'timeLogged': 0,  # Time logged in minutes
            'startTime': None,  # When task moves to IN_PROGRESS
            'endTime': None,  # When task moves to DONE
            'comments': [],  # Comments on the task
            'sentiment': sentiment,  # Sentiment analysis score
            'entities': entities,  # Extracted entities
            'estimatedEffort': estimatedEffort  # Estimated effort in hours
        }
        
        return jsonify(task), 201
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/tasks/<int:task_id>', methods=['PUT'])
def update_task(task_id):
    """Update a task's status"""
    try:
        data = request.json
        print(f"DEBUG: update_task called for task_id={task_id}, status={data.get('status')}")  # Debug log
        status = data.get('status')
        
        if not status or status not in ['TODO', 'IN_PROGRESS', 'DONE']:
            return jsonify({'error': 'Invalid status. Must be TODO, IN_PROGRESS, or DONE'}), 400
        
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        # Get the current task to check status changes
        cursor.execute('SELECT status, start_time FROM tasks WHERE id = ?', (task_id,))
        result = cursor.fetchone()
        
        if not result:
            conn.close()
            return jsonify({'error': 'Task not found'}), 404
        
        current_status, start_time = result
        
        # Handle time tracking
        current_time = datetime.now().isoformat()
        
        if status == 'IN_PROGRESS' and current_status != 'IN_PROGRESS':
            # Task is moving to IN_PROGRESS for the first time
            cursor.execute('''
                UPDATE tasks 
                SET status = ?, start_time = ?, updated_at = ?
                WHERE id = ?
            ''', (status, current_time, current_time, task_id))
        elif status == 'DONE' and current_status != 'DONE':
            # Task is moving to DONE
            end_time = current_time
            calculated_time_logged = 0
            
            # Use the start_time we already retrieved, but if it's still None, 
            # it means the task never went through IN_PROGRESS, so calculate from createdAt
            print(f"DEBUG: start_time={start_time}, end_time={end_time}")  # Debug log
            if start_time:
                try:
                    # Handle different datetime formats
                    start_time_formatted = start_time
                    if start_time.endswith('Z'):
                        start_time_formatted = start_time.replace('Z', '+00:00')
                    elif '+' not in start_time and start_time.count('-') <= 3 and 'T' in start_time:
                        # Add default timezone if not present
                        start_time_formatted = start_time + '+00:00'
                    
                    end_time_formatted = end_time
                    if end_time.endswith('Z'):
                        end_time_formatted = end_time.replace('Z', '+00:00')
                    elif '+' not in end_time and end_time.count('-') <= 3 and 'T' in end_time:
                        # Add default timezone if not present
                        end_time_formatted = end_time + '+00:00'
                    
                    print(f"DEBUG: Parsing start_time_formatted={start_time_formatted}, end_time_formatted={end_time_formatted}")  # Debug log
                    start_time_obj = datetime.fromisoformat(start_time_formatted)
                    end_time_obj = datetime.fromisoformat(end_time_formatted)
                    time_diff = (end_time_obj - start_time_obj).total_seconds() / 60  # Convert to minutes
                    calculated_time_logged = int(time_diff)
                    print(f"DEBUG: Calculated time_diff={time_diff}, calculated_time_logged={calculated_time_logged}")  # Debug log
                except ValueError as e:
                    print(f"DEBUG: Error parsing datetime: {e}")  # Debug log
                    calculated_time_logged = 0
                except Exception as e:
                    print(f"DEBUG: Unexpected error in time calculation: {e}")  # Debug log
                    calculated_time_logged = 0
            else:
                print(f"DEBUG: start_time is None, keeping calculated_time_logged={calculated_time_logged}")  # Debug log
            
            # Update the task with calculated time
            print(f"DEBUG: About to update task with time_logged={calculated_time_logged}")  # Debug log
            cursor.execute('''
                UPDATE tasks 
                SET status = ?, end_time = ?, time_logged = ?, updated_at = ?
                WHERE id = ?
            ''', (status, end_time, calculated_time_logged, current_time, task_id))
        else:
            # Regular status update
            cursor.execute('''
                UPDATE tasks 
                SET status = ?, updated_at = ?
                WHERE id = ?
            ''', (status, current_time, task_id))
        
        conn.commit()
        
        # Get the updated task
        cursor.execute('SELECT * FROM tasks WHERE id = ?', (task_id,))
        row = cursor.fetchone()
        conn.close()
        
        if row:
            updated_task = {
                'id': row[0],
                'requirement': row[1],
                'title': row[2],
                'priority': row[3],
                'status': row[4],
                'deadline': row[5],
                'assignee': row[6],
                'createdAt': row[7],
                'updatedAt': row[8],
                'timeLogged': row[9],
                'startTime': row[10],
                'endTime': row[11],
                'comments': json.loads(row[12]) if row[12] else [],
                'sentiment': row[13],
                'entities': json.loads(row[14]) if row[14] else {},
                'estimatedEffort': row[15]
            }
            return jsonify(updated_task), 200
        else:
            return jsonify({'error': 'Task not found'}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/tasks/<int:task_id>', methods=['DELETE'])
def delete_task(task_id):
    """Delete a task"""
    try:
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        cursor.execute('DELETE FROM tasks WHERE id = ?', (task_id,))
        conn.commit()
        conn.close()
        
        if cursor.rowcount > 0:
            return jsonify({'message': 'Task deleted successfully'}), 200
        else:
            return jsonify({'error': 'Task not found'}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/priorities', methods=['GET'])
def get_priority_keywords():
    """Get the priority keywords used by NLP"""
    return jsonify({
        'high': HIGH_PRIORITY_KEYWORDS,
        'medium': MEDIUM_PRIORITY_KEYWORDS,
        'low': LOW_PRIORITY_KEYWORDS
    }), 200


@app.route('/api/auth/login', methods=['POST'])
def login():
    """User login"""
    try:
        data = request.json
        username = data.get('username')
        password = data.get('password')
        
        if not username or not password:
            return jsonify({'error': 'Username and password required'}), 400
        
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        cursor.execute('SELECT id, username, password, role, email, created_at, last_login FROM users WHERE username = ?', (username,))
        user_row = cursor.fetchone()
        conn.close()
        
        if user_row and user_row[2] == password:  # Check password
            user_id = user_row[0]
            username = user_row[1]
            role = user_row[3]
            email = user_row[4]
            created_at = user_row[5]
            last_login = user_row[6]
            
            # Update last login time
            conn = sqlite3.connect('usdmp.db')
            cursor = conn.cursor()
            cursor.execute('UPDATE users SET last_login = ? WHERE id = ?', (datetime.now().isoformat(), user_id))
            conn.commit()
            conn.close()
            
            # Generate JWT token
            token = jwt.encode({
                'user_id': user_id,
                'username': username,
                'role': role,
                'exp': datetime.utcnow() + timedelta(hours=24)  # Token expires in 24 hours
            }, app.config['SECRET_KEY'], algorithm="HS256")
            
            return jsonify({
                'token': token,
                'user': {
                    'id': user_id, 
                    'username': username, 
                    'role': role,
                    'email': email,
                    'createdAt': created_at,
                    'lastLogin': last_login
                }
            }), 200
        else:
            return jsonify({'error': 'Invalid credentials'}), 401
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/auth/signup', methods=['POST'])
def signup():
    """User signup"""
    try:
        data = request.json
        username = data.get('username')
        password = data.get('password')
        email = data.get('email')
        
        if not username or not password or not email:
            return jsonify({'error': 'Username, password, and email are required'}), 400
        
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        # Check if user already exists
        cursor.execute('SELECT id FROM users WHERE username = ?', (username,))
        if cursor.fetchone():
            conn.close()
            return jsonify({'error': 'Username already exists'}), 400
        
        created_at = datetime.now().isoformat()
        
        # Get default permissions for Developer role
        cursor.execute('SELECT permissions FROM roles WHERE name = ?', ('Developer',))
        role_result = cursor.fetchone()
        permissions = json.dumps(json.loads(role_result[0]) if role_result else ['read', 'write'])
        
        cursor.execute('''
            INSERT INTO users (
                username, password, email, role, team_id, permissions,
                created_at, last_login, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            username, password, email, 'Developer', None,
            permissions,
            created_at, None, created_at
        ))
        
        user_id = cursor.lastrowid
        conn.commit()
        conn.close()
        
        # Add to audit trail
        add_audit_entry('user_created', f"User {username} created via signup", user_id)
        
        # Generate JWT token
        token = jwt.encode({
            'user_id': user_id,
            'username': username,
            'role': 'Developer',
            'exp': datetime.utcnow() + timedelta(hours=24)  # Token expires in 24 hours
        }, app.config['SECRET_KEY'], algorithm="HS256")
        
        return jsonify({
            'token': token,
            'user': {
                'id': user_id, 
                'username': username, 
                'role': 'Developer',
                'email': email,
                'createdAt': created_at,
                'lastLogin': None
            }
        }), 201
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/health', methods=['GET'])
def get_project_health():
    """Get project health metrics"""
    try:
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        cursor.execute('SELECT status FROM tasks')
        rows = cursor.fetchall()
        
        total_tasks = len(rows)
        done_tasks = len([row for row in rows if row[0] == 'DONE'])
        in_progress_tasks = len([row for row in rows if row[0] == 'IN_PROGRESS'])
        todo_tasks = len([row for row in rows if row[0] == 'TODO'])
        
        completion_percentage = 0
        if total_tasks > 0:
            completion_percentage = round((done_tasks / total_tasks) * 100, 2)
        
        health_data = {
            'totalTasks': total_tasks,
            'completedTasks': done_tasks,
            'inProgressTasks': in_progress_tasks,
            'todoTasks': todo_tasks,
            'completionPercentage': completion_percentage,
            'healthStatus': 'EXCELLENT' if completion_percentage >= 80 else 'GOOD' if completion_percentage >= 50 else 'FAIR' if completion_percentage >= 20 else 'POOR'
        }
        
        conn.close()
        return jsonify(health_data), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/analytics/time', methods=['GET'])
def get_time_analytics():
    """Get time tracking analytics"""
    try:
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        cursor.execute('SELECT time_logged, status, priority FROM tasks')
        rows = cursor.fetchall()
        
        total_time_logged = sum(row[0] for row in rows)
        
        # Time by status
        time_by_status = {
            'TODO': sum(row[0] for row in rows if row[1] == 'TODO'),
            'IN_PROGRESS': sum(row[0] for row in rows if row[1] == 'IN_PROGRESS'),
            'DONE': sum(row[0] for row in rows if row[1] == 'DONE')
        }
        
        # Time by priority
        time_by_priority = {
            'HIGH': sum(row[0] for row in rows if row[2] == 'HIGH'),
            'MEDIUM': sum(row[0] for row in rows if row[2] == 'MEDIUM'),
            'LOW': sum(row[0] for row in rows if row[2] == 'LOW')
        }
        
        # Average time to complete tasks
        completed_tasks_with_time = [row for row in rows if row[1] == 'DONE' and row[0] > 0]
        avg_completion_time = 0
        if completed_tasks_with_time:
            avg_completion_time = sum(row[0] for row in completed_tasks_with_time) / len(completed_tasks_with_time)
        
        # Count all tasks that are in DONE status as completed
        all_completed_tasks = [row for row in rows if row[1] == 'DONE']
        
        analytics_data = {
            'totalTimeLogged': total_time_logged,
            'timeByStatus': time_by_status,
            'timeByPriority': time_by_priority,
            'averageCompletionTime': round(avg_completion_time, 2),
            'completedTaskCount': len(all_completed_tasks)
        }
        
        conn.close()
        return jsonify(analytics_data), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/tasks/<int:task_id>/comments', methods=['GET'])
def get_task_comments(task_id):
    """Get all comments for a specific task"""
    try:
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        cursor.execute('SELECT comments FROM tasks WHERE id = ?', (task_id,))
        result = cursor.fetchone()
        conn.close()
        
        if not result:
            return jsonify({'error': 'Task not found'}), 404
        
        comments = json.loads(result[0]) if result[0] else []
        return jsonify(comments), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/tasks/<int:task_id>/comments', methods=['POST'])
def add_task_comment(task_id):
    """Add a comment to a specific task"""
    try:
        data = request.json
        content = data.get('content', '')
        author = data.get('author', 'Anonymous')
        
        if not content:
            return jsonify({'error': 'Comment content is required'}), 400
        
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        # Get current comments for the task
        cursor.execute('SELECT comments FROM tasks WHERE id = ?', (task_id,))
        result = cursor.fetchone()
        
        if not result:
            conn.close()
            return jsonify({'error': 'Task not found'}), 404
        
        # Parse existing comments
        existing_comments = json.loads(result[0]) if result[0] else []
        
        comment = {
            'id': int(datetime.now().timestamp() * 1000),
            'taskId': task_id,
            'author': author,
            'content': content,
            'createdAt': datetime.now().isoformat(),
            'updatedAt': datetime.now().isoformat()
        }
        
        existing_comments.append(comment)
        
        # Update the task with the new comments
        cursor.execute('UPDATE tasks SET comments = ? WHERE id = ?', (json.dumps(existing_comments), task_id))
        conn.commit()
        conn.close()
        
        return jsonify(comment), 201
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/tasks/<int:task_id>/comments/<int:comment_id>', methods=['PUT'])
def update_task_comment(task_id, comment_id):
    """Update a specific comment on a task"""
    try:
        data = request.json
        content = data.get('content', '')
        
        if not content:
            return jsonify({'error': 'Comment content is required'}), 400
        
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        # Get current comments for the task
        cursor.execute('SELECT comments FROM tasks WHERE id = ?', (task_id,))
        result = cursor.fetchone()
        
        if not result:
            conn.close()
            return jsonify({'error': 'Task not found'}), 404
        
        # Parse existing comments
        existing_comments = json.loads(result[0]) if result[0] else []
        
        # Find and update the comment
        comment_found = False
        for comment in existing_comments:
            if comment['id'] == comment_id:
                comment['content'] = content
                comment['updatedAt'] = datetime.now().isoformat()
                comment_found = True
                break
        
        if not comment_found:
            conn.close()
            return jsonify({'error': 'Comment not found'}), 404
        
        # Update the task with the modified comments
        cursor.execute('UPDATE tasks SET comments = ? WHERE id = ?', (json.dumps(existing_comments), task_id))
        conn.commit()
        conn.close()
        
        # Return the updated comment
        updated_comment = next((c for c in existing_comments if c['id'] == comment_id), None)
        return jsonify(updated_comment), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/tasks/<int:task_id>/comments/<int:comment_id>', methods=['DELETE'])
def delete_task_comment(task_id, comment_id):
    """Delete a specific comment from a task"""
    try:
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        # Get current comments for the task
        cursor.execute('SELECT comments FROM tasks WHERE id = ?', (task_id,))
        result = cursor.fetchone()
        
        if not result:
            conn.close()
            return jsonify({'error': 'Task not found'}), 404
        
        # Parse existing comments
        existing_comments = json.loads(result[0]) if result[0] else []
        
        # Find and remove the comment
        comment_found = False
        for i, comment in enumerate(existing_comments):
            if comment['id'] == comment_id:
                deleted_comment = existing_comments.pop(i)
                comment_found = True
                break
        
        if not comment_found:
            conn.close()
            return jsonify({'error': 'Comment not found'}), 404
        
        # Update the task with the modified comments
        cursor.execute('UPDATE tasks SET comments = ? WHERE id = ?', (json.dumps(existing_comments), task_id))
        conn.commit()
        conn.close()
        
        return jsonify({'message': 'Comment deleted successfully'}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/milestones', methods=['GET'])
def get_milestones():
    """Get all milestones"""
    try:
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM milestones ORDER BY created_at DESC')
        rows = cursor.fetchall()
        
        milestones = []
        for row in rows:
            milestone = {
                'id': row[0],
                'title': row[1],
                'description': row[2],
                'targetDate': row[3],
                'status': row[4],
                'createdAt': row[5],
                'updatedAt': row[6],
                'tasks': json.loads(row[7]) if row[7] else []
            }
            milestones.append(milestone)
        
        conn.close()
        return jsonify(milestones), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/milestones', methods=['POST'])
def create_milestone():
    """Create a new milestone"""
    try:
        data = request.json
        title = data.get('title', '')
        description = data.get('description', '')
        targetDate = data.get('targetDate', '')
        status = data.get('status', 'PLANNED')  # Default status
        
        if not title:
            return jsonify({'error': 'Milestone title is required'}), 400
        
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        created_at = datetime.now().isoformat()
        updated_at = created_at
        
        cursor.execute('''
            INSERT INTO milestones (
                title, description, target_date, status,
                created_at, updated_at, tasks
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (
            title,
            description,
            targetDate,
            status,
            created_at,
            updated_at,
            json.dumps([])  # Tasks associated with this milestone
        ))
        
        milestone_id = cursor.lastrowid
        conn.commit()
        conn.close()
        
        milestone = {
            'id': milestone_id,
            'title': title,
            'description': description,
            'targetDate': targetDate,
            'status': status,  # PLANNED, IN_PROGRESS, COMPLETED, DELAYED
            'createdAt': created_at,
            'updatedAt': updated_at,
            'tasks': []  # Tasks associated with this milestone
        }
        
        return jsonify(milestone), 201
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/milestones/<int:milestone_id>', methods=['PUT'])
def update_milestone(milestone_id):
    """Update a milestone"""
    try:
        data = request.json
        
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        # Get the current milestone
        cursor.execute('SELECT * FROM milestones WHERE id = ?', (milestone_id,))
        result = cursor.fetchone()
        
        if not result:
            conn.close()
            return jsonify({'error': 'Milestone not found'}), 404
        
        # Update allowed fields
        title = data.get('title', result[1])
        description = data.get('description', result[2])
        target_date = data.get('targetDate', result[3])
        status = data.get('status', result[4])
        updated_at = datetime.now().isoformat()
        
        cursor.execute('''
            UPDATE milestones 
            SET title = ?, description = ?, target_date = ?, status = ?, updated_at = ?
            WHERE id = ?
        ''', (title, description, target_date, status, updated_at, milestone_id))
        
        conn.commit()
        
        # Get the updated milestone
        cursor.execute('SELECT * FROM milestones WHERE id = ?', (milestone_id,))
        row = cursor.fetchone()
        conn.close()
        
        if row:
            updated_milestone = {
                'id': row[0],
                'title': row[1],
                'description': row[2],
                'targetDate': row[3],
                'status': row[4],
                'createdAt': row[5],
                'updatedAt': row[6],
                'tasks': json.loads(row[7]) if row[7] else []
            }
            return jsonify(updated_milestone), 200
        else:
            return jsonify({'error': 'Milestone not found'}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/milestones/<int:milestone_id>', methods=['DELETE'])
def delete_milestone(milestone_id):
    """Delete a milestone"""
    try:
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        cursor.execute('DELETE FROM milestones WHERE id = ?', (milestone_id,))
        conn.commit()
        conn.close()
        
        if cursor.rowcount > 0:
            return jsonify({'message': 'Milestone deleted successfully'}), 200
        else:
            return jsonify({'error': 'Milestone not found'}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/milestones/<int:milestone_id>/tasks', methods=['GET'])
def get_milestone_tasks(milestone_id):
    """Get all tasks associated with a milestone"""
    try:
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        # Get milestone
        cursor.execute('SELECT tasks FROM milestones WHERE id = ?', (milestone_id,))
        result = cursor.fetchone()
        
        if not result:
            conn.close()
            return jsonify({'error': 'Milestone not found'}), 404
        
        # Parse task IDs
        task_ids = json.loads(result[0]) if result[0] else []
        
        # Get tasks
        placeholders = ','.join('?' * len(task_ids)) if task_ids else 'NULL'
        if task_ids:
            cursor.execute(f'SELECT * FROM tasks WHERE id IN ({placeholders}) ORDER BY created_at DESC', task_ids)
        else:
            cursor.execute('SELECT * FROM tasks WHERE id IS NULL')  # No results
        
        rows = cursor.fetchall()
        tasks = []
        for row in rows:
            task = {
                'id': row[0],
                'requirement': row[1],
                'title': row[2],
                'priority': row[3],
                'status': row[4],
                'deadline': row[5],
                'assignee': row[6],
                'createdAt': row[7],
                'updatedAt': row[8],
                'timeLogged': row[9],
                'startTime': row[10],
                'endTime': row[11],
                'comments': json.loads(row[12]) if row[12] else [],
                'sentiment': row[13],
                'entities': json.loads(row[14]) if row[14] else {},
                'estimatedEffort': row[15]
            }
            tasks.append(task)
        
        conn.close()
        return jsonify(tasks), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/milestones/<int:milestone_id>/tasks', methods=['POST'])
def add_task_to_milestone(milestone_id):
    """Add a task to a milestone"""
    try:
        data = request.json
        task_id = data.get('taskId')
        
        if not task_id:
            return jsonify({'error': 'Task ID is required'}), 400
        
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        # Get the milestone
        cursor.execute('SELECT tasks FROM milestones WHERE id = ?', (milestone_id,))
        result = cursor.fetchone()
        
        if not result:
            conn.close()
            return jsonify({'error': 'Milestone not found'}), 404
        
        # Check if task exists
        cursor.execute('SELECT id FROM tasks WHERE id = ?', (task_id,))
        task_result = cursor.fetchone()
        if not task_result:
            conn.close()
            return jsonify({'error': 'Task not found'}), 404
        
        # Parse existing tasks
        existing_tasks = json.loads(result[0]) if result[0] else []
        
        # Add task to milestone if not already added
        if task_id not in existing_tasks:
            existing_tasks.append(task_id)
            updated_at = datetime.now().isoformat()
            
            # Update the milestone with the new tasks
            cursor.execute('UPDATE milestones SET tasks = ?, updated_at = ? WHERE id = ?', (json.dumps(existing_tasks), updated_at, milestone_id))
            conn.commit()
        
        # Get the updated milestone
        cursor.execute('SELECT * FROM milestones WHERE id = ?', (milestone_id,))
        row = cursor.fetchone()
        conn.close()
        
        if row:
            updated_milestone = {
                'id': row[0],
                'title': row[1],
                'description': row[2],
                'targetDate': row[3],
                'status': row[4],
                'createdAt': row[5],
                'updatedAt': row[6],
                'tasks': json.loads(row[7]) if row[7] else []
            }
            return jsonify(updated_milestone), 200
        else:
            return jsonify({'error': 'Milestone not found'}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/milestones/<int:milestone_id>/tasks/<int:task_id>', methods=['DELETE'])
def remove_task_from_milestone(milestone_id, task_id):
    """Remove a task from a milestone"""
    try:
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        # Get the milestone
        cursor.execute('SELECT tasks FROM milestones WHERE id = ?', (milestone_id,))
        result = cursor.fetchone()
        
        if not result:
            conn.close()
            return jsonify({'error': 'Milestone not found'}), 404
        
        # Parse existing tasks
        existing_tasks = json.loads(result[0]) if result[0] else []
        
        # Remove task from milestone
        if task_id in existing_tasks:
            existing_tasks.remove(task_id)
            updated_at = datetime.now().isoformat()
            
            # Update the milestone with the modified tasks
            cursor.execute('UPDATE milestones SET tasks = ?, updated_at = ? WHERE id = ?', (json.dumps(existing_tasks), updated_at, milestone_id))
            conn.commit()
        
        conn.close()
        
        return jsonify({'message': 'Task removed from milestone successfully'}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# Communication and Notification Endpoints
@app.route('/api/notifications/email', methods=['POST'])
def send_email_notification():
    """Send an email notification (simulated)"""
    try:
        data = request.json
        recipient = data.get('recipient')
        subject = data.get('subject')
        body = data.get('body')
        
        # In a real implementation, this would send an actual email
        # For now, we'll just log it and return success
        print(f"Email notification to {recipient}: {subject} - {body}")
        
        return jsonify({'message': 'Email notification sent successfully'}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/notifications/slack', methods=['POST'])
def send_slack_notification():
    """Send a Slack notification (simulated)"""
    try:
        data = request.json
        channel = data.get('channel')
        message = data.get('message')
        
        # In a real implementation, this would call the Slack API
        # For now, we'll just log it and return success
        print(f"Slack notification to {channel}: {message}")
        
        return jsonify({'message': 'Slack notification sent successfully'}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/notifications/push', methods=['POST'])
def send_push_notification():
    """Send a push notification (simulated)"""
    try:
        data = request.json
        user_id = data.get('userId')
        title = data.get('title')
        body = data.get('body')
        
        # In a real implementation, this would send a push notification
        # For now, we'll just log it and return success
        print(f"Push notification to user {user_id}: {title} - {body}")
        
        return jsonify({'message': 'Push notification sent successfully'}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/notifications/rules', methods=['GET'])
def get_notification_rules():
    """Get notification rules"""
    try:
        # Return default notification rules
        rules = {
            'email_on_assignment': True,
            'email_on_status_change': True,
            'push_on_deadline': True,
            'slack_on_milestone': False,
            'custom_rules': []
        }
        return jsonify(rules), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/notifications/rules', methods=['PUT'])
def update_notification_rules():
    """Update notification rules"""
    try:
        data = request.json
        # In a real implementation, this would update the rules in storage
        # For now, we'll just return the updated rules
        updated_rules = data
        return jsonify(updated_rules), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# Advanced User Management Endpoints
@app.route('/api/users', methods=['GET'])
def get_users():
    """Get all users"""
    try:
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        cursor.execute('SELECT id, username, email, role, team_id, permissions, created_at, last_login, updated_at FROM users')
        rows = cursor.fetchall()
        
        users = []
        for row in rows:
            user = {
                'id': row[0],
                'username': row[1],
                'email': row[2],
                'role': row[3],
                'teamId': row[4],
                'permissions': json.loads(row[5]) if row[5] else [],
                'createdAt': row[6],
                'lastLogin': row[7],
                'updatedAt': row[8]
            }
            users.append(user)
        
        conn.close()
        return jsonify(users), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/users', methods=['POST'])
def create_user():
    """Create a new user"""
    try:
        data = request.json
        username = data.get('username')
        password = data.get('password')
        email = data.get('email')
        role = data.get('role', 'Developer')
        team_id = data.get('teamId')
        
        if not username or not password or not email:
            return jsonify({'error': 'Username, password, and email are required'}), 400
        
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        # Check if user already exists
        cursor.execute('SELECT id FROM users WHERE username = ?', (username,))
        if cursor.fetchone():
            conn.close()
            return jsonify({'error': 'Username already exists'}), 400
        
        # Get role permissions
        cursor.execute('SELECT permissions FROM roles WHERE name = ?', (role,))
        role_result = cursor.fetchone()
        permissions = json.loads(role_result[0]) if role_result else ['read']
        
        created_at = datetime.now().isoformat()
        
        cursor.execute('''
            INSERT INTO users (
                username, password, email, role, team_id, permissions,
                created_at, last_login, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            username, password, email, role, team_id,
            json.dumps(permissions),
            created_at, None, created_at
        ))
        
        user_id = cursor.lastrowid
        conn.commit()
        conn.close()
        
        # Add to audit trail
        add_audit_entry('user_created', f"User {username} created by admin", 1)  # Assuming admin id is 1
        
        # Return user without password
        user_response = {
            'id': user_id,
            'username': username,
            'email': email,
            'role': role,
            'teamId': team_id,
            'permissions': permissions,
            'createdAt': created_at,
            'lastLogin': None,
            'updatedAt': created_at
        }
        return jsonify(user_response), 201
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/users/<int:user_id>', methods=['PUT'])
def update_user(user_id):
    """Update a user"""
    try:
        data = request.json
        
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        # Get the current user
        cursor.execute('SELECT username, role FROM users WHERE id = ?', (user_id,))
        result = cursor.fetchone()
        
        if not result:
            conn.close()
            return jsonify({'error': 'User not found'}), 404
        
        current_username, current_role = result
        
        # Update allowed fields
        role = data.get('role', current_role)
        team_id = data.get('teamId')
        email = data.get('email')
        updated_at = datetime.now().isoformat()
        
        # Get role permissions if role is being updated
        if 'role' in data:
            cursor.execute('SELECT permissions FROM roles WHERE name = ?', (role,))
            role_result = cursor.fetchone()
            permissions = json.dumps(json.loads(role_result[0]) if role_result else ['read'])
        else:
            cursor.execute('SELECT permissions FROM users WHERE id = ?', (user_id,))
            permissions = cursor.fetchone()[0]
        
        cursor.execute('''
            UPDATE users 
            SET role = ?, team_id = ?, email = ?, permissions = ?, updated_at = ?
            WHERE id = ?
        ''', (role, team_id, email, permissions, updated_at, user_id))
        
        conn.commit()
        
        # Get the updated user
        cursor.execute('SELECT id, username, email, role, team_id, permissions, created_at, last_login, updated_at FROM users WHERE id = ?', (user_id,))
        row = cursor.fetchone()
        conn.close()
        
        if row:
            updated_user = {
                'id': row[0],
                'username': row[1],
                'email': row[2],
                'role': row[3],
                'teamId': row[4],
                'permissions': json.loads(row[5]) if row[5] else [],
                'createdAt': row[6],
                'lastLogin': row[7],
                'updatedAt': row[8]
            }
            
            # Add to audit trail
            add_audit_entry('user_updated', f"User {updated_user['username']} updated", 1)  # Assuming admin id is 1
            
            return jsonify(updated_user), 200
        else:
            return jsonify({'error': 'User not found'}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/users/<int:user_id>', methods=['DELETE'])
def delete_user(user_id):
    """Delete a user"""
    try:
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        # Get the user's username before deletion
        cursor.execute('SELECT username FROM users WHERE id = ?', (user_id,))
        result = cursor.fetchone()
        
        if not result:
            conn.close()
            return jsonify({'error': 'User not found'}), 404
        
        username = result[0]
        
        cursor.execute('DELETE FROM users WHERE id = ?', (user_id,))
        conn.commit()
        conn.close()
        
        # Add to audit trail
        add_audit_entry('user_deleted', f"User {username} deleted", 1)  # Assuming admin id is 1
        
        return jsonify({'message': 'User deleted successfully'}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/teams', methods=['GET'])
def get_teams():
    """Get all teams"""
    try:
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM teams ORDER BY created_at DESC')
        rows = cursor.fetchall()
        
        teams = []
        for row in rows:
            team = {
                'id': row[0],
                'name': row[1],
                'description': row[2],
                'createdAt': row[3],
                'updatedAt': row[4],
                'members': json.loads(row[5]) if row[5] else []
            }
            teams.append(team)
        
        conn.close()
        return jsonify(teams), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/teams', methods=['POST'])
def create_team():
    """Create a new team"""
    try:
        data = request.json
        name = data.get('name')
        description = data.get('description', '')
        
        if not name:
            return jsonify({'error': 'Team name is required'}), 400
        
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        created_at = datetime.now().isoformat()
        
        cursor.execute('''
            INSERT INTO teams (
                name, description, created_at, updated_at, members
            ) VALUES (?, ?, ?, ?, ?)
        ''', (
            name, description, created_at, created_at, json.dumps([])
        ))
        
        team_id = cursor.lastrowid
        conn.commit()
        conn.close()
        
        team = {
            'id': team_id,
            'name': name,
            'description': description,
            'createdAt': created_at,
            'members': []
        }
        
        # Add to audit trail
        add_audit_entry('team_created', f"Team {name} created", 1)  # Assuming admin id is 1
        
        return jsonify(team), 201
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/teams/<int:team_id>', methods=['PUT'])
def update_team(team_id):
    """Update a team"""
    try:
        data = request.json
        
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        # Get the current team
        cursor.execute('SELECT name FROM teams WHERE id = ?', (team_id,))
        result = cursor.fetchone()
        
        if not result:
            conn.close()
            return jsonify({'error': 'Team not found'}), 404
        
        current_name = result[0]
        
        # Update allowed fields
        name = data.get('name', current_name)
        description = data.get('description')
        updated_at = datetime.now().isoformat()
        
        if description is not None:
            cursor.execute('UPDATE teams SET name = ?, description = ?, updated_at = ? WHERE id = ?', (name, description, updated_at, team_id))
        else:
            cursor.execute('UPDATE teams SET name = ?, updated_at = ? WHERE id = ?', (name, updated_at, team_id))
        
        conn.commit()
        
        # Get the updated team
        cursor.execute('SELECT * FROM teams WHERE id = ?', (team_id,))
        row = cursor.fetchone()
        conn.close()
        
        if row:
            updated_team = {
                'id': row[0],
                'name': row[1],
                'description': row[2],
                'createdAt': row[3],
                'updatedAt': row[4],
                'members': json.loads(row[5]) if row[5] else []
            }
            
            # Add to audit trail
            add_audit_entry('team_updated', f"Team {updated_team['name']} updated", 1)  # Assuming admin id is 1
            
            return jsonify(updated_team), 200
        else:
            return jsonify({'error': 'Team not found'}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/teams/<int:team_id>', methods=['DELETE'])
def delete_team(team_id):
    """Delete a team"""
    try:
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        # Get the team's name before deletion
        cursor.execute('SELECT name FROM teams WHERE id = ?', (team_id,))
        result = cursor.fetchone()
        
        if not result:
            conn.close()
            return jsonify({'error': 'Team not found'}), 404
        
        team_name = result[0]
        
        cursor.execute('DELETE FROM teams WHERE id = ?', (team_id,))
        conn.commit()
        conn.close()
        
        # Add to audit trail
        add_audit_entry('team_deleted', f"Team {team_name} deleted", 1)  # Assuming admin id is 1
        
        return jsonify({'message': 'Team deleted successfully'}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/teams/<int:team_id>/members', methods=['POST'])
def add_member_to_team(team_id):
    """Add a member to a team"""
    try:
        data = request.json
        user_id = data.get('userId')
        
        if not user_id:
            return jsonify({'error': 'User ID is required'}), 400
        
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        # Get the team
        cursor.execute('SELECT name, members FROM teams WHERE id = ?', (team_id,))
        team_result = cursor.fetchone()
        if not team_result:
            conn.close()
            return jsonify({'error': 'Team not found'}), 404
        
        team_name = team_result[0]
        team_members = json.loads(team_result[1]) if team_result[1] else []
        
        # Check if user exists
        cursor.execute('SELECT username FROM users WHERE id = ?', (user_id,))
        user_result = cursor.fetchone()
        if not user_result:
            conn.close()
            return jsonify({'error': 'User not found'}), 404
        
        username = user_result[0]
        
        # Add user to team if not already added
        if user_id not in team_members:
            team_members.append(user_id)
            updated_at = datetime.now().isoformat()
            
            # Update team
            cursor.execute('UPDATE teams SET members = ?, updated_at = ? WHERE id = ?', (json.dumps(team_members), updated_at, team_id))
            
            # Update user's team
            cursor.execute('UPDATE users SET team_id = ? WHERE id = ?', (team_id, user_id))
        
        conn.commit()
        conn.close()
        
        # Add to audit trail
        add_audit_entry('member_added', f"User {username} added to team {team_name}", 1)  # Assuming admin id is 1
        
        # Return updated team
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM teams WHERE id = ?', (team_id,))
        row = cursor.fetchone()
        conn.close()
        
        if row:
            updated_team = {
                'id': row[0],
                'name': row[1],
                'description': row[2],
                'createdAt': row[3],
                'updatedAt': row[4],
                'members': json.loads(row[5]) if row[5] else []
            }
            return jsonify(updated_team), 200
        else:
            return jsonify({'error': 'Team not found'}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/teams/<int:team_id>/members/<int:user_id>', methods=['DELETE'])
def remove_member_from_team(team_id, user_id):
    """Remove a member from a team"""
    try:
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        # Get the team
        cursor.execute('SELECT name, members FROM teams WHERE id = ?', (team_id,))
        team_result = cursor.fetchone()
        if not team_result:
            conn.close()
            return jsonify({'error': 'Team not found'}), 404
        
        team_name = team_result[0]
        team_members = json.loads(team_result[1]) if team_result[1] else []
        
        # Get user's username
        cursor.execute('SELECT username FROM users WHERE id = ?', (user_id,))
        user_result = cursor.fetchone()
        if not user_result:
            conn.close()
            return jsonify({'error': 'User not found'}), 404
        
        username = user_result[0]
        
        # Remove user from team
        if user_id in team_members:
            team_members.remove(user_id)
            updated_at = datetime.now().isoformat()
            
            # Update team
            cursor.execute('UPDATE teams SET members = ?, updated_at = ? WHERE id = ?', (json.dumps(team_members), updated_at, team_id))
            
            # Update user's team to None
            cursor.execute('UPDATE users SET team_id = NULL WHERE id = ?', (user_id,))
        
        conn.commit()
        conn.close()
        
        # Add to audit trail
        add_audit_entry('member_removed', f"User {username} removed from team {team_name}", 1)  # Assuming admin id is 1
        
        return jsonify({'message': 'Member removed from team successfully'}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/roles', methods=['GET'])
def get_roles():
    """Get all roles"""
    try:
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM roles ORDER BY id')
        rows = cursor.fetchall()
        
        roles = []
        for row in rows:
            role = {
                'id': row[0],
                'name': row[1],
                'permissions': json.loads(row[2]) if row[2] else []
            }
            roles.append(role)
        
        conn.close()
        return jsonify(roles), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/roles', methods=['POST'])
def create_role():
    """Create a new role"""
    try:
        data = request.json
        name = data.get('name')
        permissions = data.get('permissions', [])
        
        if not name:
            return jsonify({'error': 'Role name is required'}), 400
        
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT INTO roles (
                name, permissions
            ) VALUES (?, ?)
        ''', (
            name, json.dumps(permissions)
        ))
        
        role_id = cursor.lastrowid
        conn.commit()
        conn.close()
        
        role = {
            'id': role_id,
            'name': name,
            'permissions': permissions
        }
        
        # Add to audit trail
        add_audit_entry('role_created', f"Role {name} created", 1)  # Assuming admin id is 1
        
        return jsonify(role), 201
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/audit-trail', methods=['GET'])
def get_audit_trail():
    """Get audit trail entries"""
    try:
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM audit_trail ORDER BY timestamp DESC')
        rows = cursor.fetchall()
        
        audit_trail = []
        for row in rows:
            entry = {
                'id': row[0],
                'action': row[1],
                'description': row[2],
                'userId': row[3],
                'timestamp': row[4]
            }
            audit_trail.append(entry)
        
        conn.close()
        return jsonify(audit_trail), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


def add_audit_entry(action: str, description: str, user_id: int):
    """Add an entry to the audit trail"""
    conn = sqlite3.connect('usdmp.db')
    cursor = conn.cursor()
    
    timestamp = datetime.now().isoformat()
    
    cursor.execute('''
        INSERT INTO audit_trail (
            action, description, user_id, timestamp
        ) VALUES (?, ?, ?, ?)
    ''', (action, description, user_id, timestamp))
    
    conn.commit()
    conn.close()


# Data Management Endpoints
@app.route('/api/data/backup', methods=['GET'])
def backup_data():
    """Backup all application data"""
    try:
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        # Get tasks
        cursor.execute('SELECT * FROM tasks')
        task_rows = cursor.fetchall()
        tasks = []
        for row in task_rows:
            task = {
                'id': row[0],
                'requirement': row[1],
                'title': row[2],
                'priority': row[3],
                'status': row[4],
                'deadline': row[5],
                'assignee': row[6],
                'createdAt': row[7],
                'updatedAt': row[8],
                'timeLogged': row[9],
                'startTime': row[10],
                'endTime': row[11],
                'comments': json.loads(row[12]) if row[12] else [],
                'sentiment': row[13],
                'entities': json.loads(row[14]) if row[14] else {},
                'estimatedEffort': row[15]
            }
            tasks.append(task)
        
        # Get users (without passwords)
        cursor.execute('SELECT id, username, email, role, team_id, permissions, created_at, last_login, updated_at FROM users')
        user_rows = cursor.fetchall()
        users = []
        for row in user_rows:
            user = {
                'id': row[0],
                'username': row[1],
                'email': row[2],
                'role': row[3],
                'teamId': row[4],
                'permissions': json.loads(row[5]) if row[5] else [],
                'createdAt': row[6],
                'lastLogin': row[7],
                'updatedAt': row[8]
            }
            users.append(user)
        
        # Get teams
        cursor.execute('SELECT * FROM teams')
        team_rows = cursor.fetchall()
        teams = []
        for row in team_rows:
            team = {
                'id': row[0],
                'name': row[1],
                'description': row[2],
                'createdAt': row[3],
                'updatedAt': row[4],
                'members': json.loads(row[5]) if row[5] else []
            }
            teams.append(team)
        
        # Get roles
        cursor.execute('SELECT * FROM roles')
        role_rows = cursor.fetchall()
        roles = []
        for row in role_rows:
            role = {
                'id': row[0],
                'name': row[1],
                'permissions': json.loads(row[2]) if row[2] else []
            }
            roles.append(role)
        
        # Get milestones
        cursor.execute('SELECT * FROM milestones')
        milestone_rows = cursor.fetchall()
        milestones = []
        for row in milestone_rows:
            milestone = {
                'id': row[0],
                'title': row[1],
                'description': row[2],
                'targetDate': row[3],
                'status': row[4],
                'createdAt': row[5],
                'updatedAt': row[6],
                'tasks': json.loads(row[7]) if row[7] else []
            }
            milestones.append(milestone)
        
        # Get audit trail
        cursor.execute('SELECT * FROM audit_trail ORDER BY timestamp DESC')
        audit_rows = cursor.fetchall()
        audit_trail = []
        for row in audit_rows:
            entry = {
                'id': row[0],
                'action': row[1],
                'description': row[2],
                'userId': row[3],
                'timestamp': row[4]
            }
            audit_trail.append(entry)
        
        backup = {
            'tasks': tasks,
            'users': users,
            'teams': teams,
            'roles': roles,
            'milestones': milestones,
            'audit_trail': audit_trail,
            'backup_date': datetime.now().isoformat()
        }
        
        conn.close()
        return jsonify(backup), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/data/restore', methods=['POST'])
def restore_data():
    """Restore application data from backup"""
    try:
        data = request.json
        
        # Validate backup data structure
        required_keys = ['tasks', 'users', 'teams', 'roles', 'milestones', 'audit_trail']
        if not all(key in data for key in required_keys):
            return jsonify({'error': 'Invalid backup data structure'}), 400
        
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        # Clear existing data
        cursor.execute('DELETE FROM tasks')
        cursor.execute('DELETE FROM users')
        cursor.execute('DELETE FROM teams')
        cursor.execute('DELETE FROM roles')
        cursor.execute('DELETE FROM milestones')
        cursor.execute('DELETE FROM audit_trail')
        
        # Restore tasks
        for task in data['tasks']:
            cursor.execute('''
                INSERT INTO tasks (
                    id, requirement, title, priority, status, deadline, assignee,
                    created_at, updated_at, time_logged, start_time, end_time,
                    comments, sentiment, entities, estimated_effort
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                task['id'],
                task['requirement'],
                task['title'],
                task['priority'],
                task['status'],
                task['deadline'],
                task['assignee'],
                task['createdAt'],
                task['updatedAt'],
                task['timeLogged'],
                task['startTime'],
                task['endTime'],
                json.dumps(task['comments']),
                task['sentiment'],
                json.dumps(task['entities']),
                task['estimatedEffort']
            ))
        
        # Restore users
        for user in data['users']:
            cursor.execute('''
                INSERT INTO users (
                    id, username, password, email, role, team_id, permissions,
                    created_at, last_login, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                user['id'],
                user['username'],
                'default123',  # Set a default password for security
                user['email'],
                user['role'],
                user['teamId'],
                json.dumps(user['permissions']),
                user['createdAt'],
                user['lastLogin'],
                user['updatedAt']
            ))
        
        # Restore teams
        for team in data['teams']:
            cursor.execute('''
                INSERT INTO teams (
                    id, name, description, created_at, updated_at, members
                ) VALUES (?, ?, ?, ?, ?, ?)
            ''', (
                team['id'],
                team['name'],
                team['description'],
                team['createdAt'],
                team['updatedAt'],
                json.dumps(team['members'])
            ))
        
        # Restore roles
        for role in data['roles']:
            cursor.execute('''
                INSERT INTO roles (
                    id, name, permissions
                ) VALUES (?, ?, ?)
            ''', (
                role['id'],
                role['name'],
                json.dumps(role['permissions'])
            ))
        
        # Restore milestones
        for milestone in data['milestones']:
            cursor.execute('''
                INSERT INTO milestones (
                    id, title, description, target_date, status, created_at, updated_at, tasks
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                milestone['id'],
                milestone['title'],
                milestone['description'],
                milestone['targetDate'],
                milestone['status'],
                milestone['createdAt'],
                milestone['updatedAt'],
                json.dumps(milestone['tasks'])
            ))
        
        # Restore audit trail
        for entry in data['audit_trail']:
            cursor.execute('''
                INSERT INTO audit_trail (
                    id, action, description, user_id, timestamp
                ) VALUES (?, ?, ?, ?, ?)
            ''', (
                entry['id'],
                entry['action'],
                entry['description'],
                entry['userId'],
                entry['timestamp']
            ))
        
        conn.commit()
        conn.close()
        
        # Add to audit trail
        add_audit_entry('data_restored', 'Application data restored from backup', 1)  # Assuming admin id is 1
        
        return jsonify({'message': 'Data restored successfully'}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/data/export', methods=['GET'])
def export_data():
    """Export tasks data in various formats"""
    try:
        export_format = request.args.get('format', 'json')
        
        conn = sqlite3.connect('usdmp.db')
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM tasks ORDER BY created_at DESC')
        rows = cursor.fetchall()
        
        tasks = []
        for row in rows:
            task = {
                'id': row[0],
                'requirement': row[1],
                'title': row[2],
                'priority': row[3],
                'status': row[4],
                'deadline': row[5],
                'assignee': row[6],
                'createdAt': row[7],
                'updatedAt': row[8],
                'timeLogged': row[9],
                'startTime': row[10],
                'endTime': row[11],
                'comments': json.loads(row[12]) if row[12] else [],
                'sentiment': row[13],
                'entities': json.loads(row[14]) if row[14] else {},
                'estimatedEffort': row[15]
            }
            tasks.append(task)
        
        conn.close()
        
        if export_format == 'csv':
            # Create CSV export
            import io
            import csv
            
            output = io.StringIO()
            writer = csv.writer(output)
            
            # Write header
            writer.writerow(['ID', 'Title', 'Requirement', 'Priority', 'Status', 'Assignee', 'Deadline', 'TimeLogged', 'StartTime', 'EndTime', 'Sentiment', 'EstimatedEffort'])
            
            # Write data rows
            for task in tasks:
                writer.writerow([
                    task.get('id', ''),
                    task.get('title', ''),
                    task.get('requirement', ''),
                    task.get('priority', ''),
                    task.get('status', ''),
                    task.get('assignee', ''),
                    task.get('deadline', ''),
                    task.get('timeLogged', 0),
                    task.get('startTime', ''),
                    task.get('endTime', ''),
                    task.get('sentiment', 0),
                    task.get('estimatedEffort', 0)
                ])
            
            output.seek(0)
            csv_data = output.getvalue()
            output.close()
            
            return csv_data, 200, {'Content-Type': 'text/csv', 'Content-Disposition': 'attachment; filename=tasks.csv'}
        
        # Default to JSON export
        return jsonify(tasks), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/data/import', methods=['POST'])
def import_data():
    """Import tasks data from various formats"""
    try:
        content_type = request.headers.get('Content-Type', '')
        
        if 'application/json' in content_type:
            data = request.json
            
            # Validate that data is a list of tasks
            if not isinstance(data, list):
                return jsonify({'error': 'Invalid data format. Expected a list of tasks'}), 400
            
            imported_tasks = []
            for task_data in data:
                # Validate required fields
                if 'requirement' not in task_data:
                    return jsonify({'error': 'Each task must have a requirement field'}), 400
                
                # Add default values for missing fields
                if 'id' not in task_data:
                    task_data['id'] = int(datetime.now().timestamp() * 1000)
                if 'priority' not in task_data:
                    task_data['priority'] = analyze_priority(task_data['requirement'])
                if 'status' not in task_data:
                    task_data['status'] = 'TODO'
                if 'createdAt' not in task_data:
                    task_data['createdAt'] = datetime.now().isoformat()
                if 'updatedAt' not in task_data:
                    task_data['updatedAt'] = datetime.now().isoformat()
                if 'timeLogged' not in task_data:
                    task_data['timeLogged'] = 0
                if 'comments' not in task_data:
                    task_data['comments'] = []
                if 'sentiment' not in task_data:
                    task_data['sentiment'] = analyze_sentiment(task_data['requirement'])
                if 'entities' not in task_data:
                    task_data['entities'] = extract_entities(task_data['requirement'])
                if 'estimatedEffort' not in task_data:
                    task_data['estimatedEffort'] = estimate_effort(task_data['requirement'])
                
                imported_tasks.append(task_data)
            
            # Add tasks to database
            conn = sqlite3.connect('usdmp.db')
            cursor = conn.cursor()
            
            for task_data in imported_tasks:
                cursor.execute('''
                    INSERT INTO tasks (
                        id, requirement, title, priority, status, deadline, assignee,
                        created_at, updated_at, time_logged, start_time, end_time,
                        comments, sentiment, entities, estimated_effort
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''', (
                    task_data['id'],
                    task_data['requirement'],
                    task_data['title'],
                    task_data['priority'],
                    task_data['status'],
                    task_data['deadline'],
                    task_data['assignee'],
                    task_data['createdAt'],
                    task_data['updatedAt'],
                    task_data['timeLogged'],
                    task_data['startTime'],
                    task_data['endTime'],
                    json.dumps(task_data['comments']),
                    task_data['sentiment'],
                    json.dumps(task_data['entities']),
                    task_data['estimatedEffort']
                ))
            
            conn.commit()
            conn.close()
            
            # Add to audit trail
            add_audit_entry('data_imported', f'Imported {len(imported_tasks)} tasks', 1)  # Assuming admin id is 1
            
            return jsonify({'message': f'Successfully imported {len(imported_tasks)} tasks', 'imported_tasks': imported_tasks}), 200
        
        return jsonify({'error': 'Unsupported content type. Use application/json'}), 400
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/custom-fields', methods=['GET'])
def get_custom_fields():
    """Get custom fields for tasks"""
    try:
        # In a real implementation, this would fetch from a custom fields storage
        # For now, return default custom fields
        custom_fields = [
            {'id': 1, 'name': 'Project', 'type': 'text', 'required': False},
            {'id': 2, 'name': 'Category', 'type': 'select', 'options': ['Bug', 'Feature', 'Improvement'], 'required': False},
            {'id': 3, 'name': 'Story Points', 'type': 'number', 'required': False},
            {'id': 4, 'name': 'Sprint', 'type': 'text', 'required': False}
        ]
        return jsonify(custom_fields), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/custom-fields', methods=['POST'])
def create_custom_field():
    """Create a custom field for tasks"""
    try:
        data = request.json
        name = data.get('name')
        field_type = data.get('type', 'text')
        required = data.get('required', False)
        options = data.get('options', [])
        
        if not name:
            return jsonify({'error': 'Field name is required'}), 400
        
        # In a real implementation, this would store the custom field
        # For now, we'll just return the field
        new_field = {
            'id': int(datetime.now().timestamp() * 1000),
            'name': name,
            'type': field_type,
            'required': required,
            'options': options
        }
        
        # Add to audit trail
        add_audit_entry('custom_field_created', f'Created custom field: {name}', 1)  # Assuming admin id is 1
        
        return jsonify(new_field), 201
    except Exception as e:
        return jsonify({'error': str(e)}), 500


if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000)