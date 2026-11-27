# Unified Software Development Management Portal (USDMP)

USDMP is a centralized web application that integrates multiple aspects of the software development process into one platform. It uses NLP-based logic to automatically analyze requirements written in natural language and create tasks with appropriate priority assignments.

## Features

- Natural language requirement input
- NLP-based priority detection (HIGH, MEDIUM, LOW)
- Task management with status tracking (TODO, IN_PROGRESS, DONE)
- Real-time updates
- Responsive UI with drag-and-drop ready components
- Project health metrics with completion percentage
- Authentication system with user roles (Admin, Developer)
- Enhanced NLP for deadline and assignee extraction
- Task visualization with charts (status and priority distribution)

## Tech Stack
- **Frontend**: React.js, TypeScript, CSS, Recharts
- **Backend**: Python, Flask, PyJWT
- **Database**: In-memory storage (with MongoDB option)
- **NLP Logic**: Rule-based keyword analysis
- **API Communication**: REST APIs with CORS support

## Installation

### Prerequisites

- Python 3.7+
- Node.js and npm
- (Optional) MongoDB installed and running

### Backend Setup

1. Navigate to the backend directory:
```bash
cd USDMP/backend
```

2. Install Python dependencies:
```bash
pip install -r requirements.txt
```

3. Start MongoDB service (make sure it's running on default port 27017)

4. Run the Flask application:
```bash
python app.py
```

The backend will start on `http://localhost:5000`

### Frontend Setup

1. Navigate to the frontend directory:
```bash
cd USDMP/frontend
```

2. Install dependencies:
```bash
npm install
```

3. Start the development server:
```bash
npm start
```

The frontend will start on `http://localhost:3000` and will automatically connect to the backend at `http://localhost:5000` via the proxy configuration.

## Usage

1. Login to the application using your credentials (default: admin/admin123 or dev/dev123)
2. Enter a requirement in natural language in the input field
3. The system will automatically detect priority keywords and assign a priority level
4. The system will also extract deadlines and assignees if mentioned
5. The task will appear in the TODO column
6. Update task status using the buttons (TODO, IN_PROGRESS, DONE)
7. View project health metrics and charts
8. Use the logout button to securely log out
9. Delete tasks as needed

### Priority Detection Keywords

- **HIGH**: urgent, high priority, critical, asap, important, must have, crucial, vital
- **MEDIUM**: medium priority, normal, standard, regular
- **LOW**: low priority, optional, nice to have, minor

### Deadline Detection Keywords

- **Due dates**: due January 15th, 2024, by 01/15/2024, before 2024-01-15, on December 31st, 2024

### Assignee Detection Keywords

- **Assignments**: assigned to John Doe, for Jane Smith, to Bob Johnson, assign to Alice Brown

## New Features

### Project Health Metrics
- Completion percentage based on DONE tasks
- Total tasks counter
- Visual health status indicator

### Authentication System
- Login with username/password
- Role-based access (Admin, Developer)
- JWT-based secure authentication

### Enhanced NLP
- Deadline extraction from requirement text
- Assignee extraction from requirement text

### Task Visualization
- Pie chart showing task status distribution
- Bar chart showing task priority distribution

## API Endpoints

### Task Management
- `GET /api/tasks` - Get all tasks
- `POST /api/tasks` - Create a new task (requires requirement text)
- `PUT /api/tasks/<task_id>` - Update a task status
- `DELETE /api/tasks/<task_id>` - Delete a task

### Authentication
- `POST /api/auth/login` - Authenticate user and return JWT token

### Analytics
- `GET /api/health` - Get project health metrics

### NLP
- `GET /api/priorities` - Get the priority keywords used by NLP

## Architecture

The application follows a microservice architecture with a React frontend communicating with a Flask backend via REST APIs. The backend handles all business logic including NLP-based priority analysis and database operations.

## Development

The application is designed to be easily extensible. New features can be added to either the frontend or backend independently.

## License

This project is created for educational purposes as part of a hackathon project.
