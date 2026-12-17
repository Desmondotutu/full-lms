#!/bin/bash
# ==============================================================================
# AviatoLMS Development Startup Script (Single-Tenant Mode)
# ==============================================================================
# This script starts Django development server and React dev server.
# Prerequisites: PostgreSQL and Redis running locally, Python virtual environment activated.
# ==============================================================================

set -e

# Colors for output
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

echo "=========================================="
echo "  AviatoLMS Development Server Startup"
echo "=========================================="

# Check virtual environment
if [ ! -d ".venv" ]; then
    echo -e "${YELLOW}Virtual environment not found. Run: python -m venv .venv${NC}"
    exit 1
fi

# Activate virtual environment
source .venv/bin/activate || source .venv/Scripts/activate

# Check .env file
if [ ! -f ".env" ]; then
    echo -e "${YELLOW}Creating .env file from .env.example...${NC}"
    cp .env.example .env
    echo -e "${YELLOW}Please edit .env with your credentials before running.${NC}"
    exit 1
fi

# Install dependencies if needed
if ! python -c "import django" 2>/dev/null; then
    echo -e "${YELLOW}Installing Python dependencies...${NC}"
    pip install -r requirements.txt
fi

# Check PostgreSQL
echo -e "${GREEN}Checking PostgreSQL connection...${NC}"
python -c "
import django, os
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'flexicash.settings')
django.setup()
from django.db import connection
connection.ensure_connection()
print('  PostgreSQL: Connected')
except Exception as e:
    print(f'  PostgreSQL: FAILED - {e}')
    exit(1)
"

# Run migrations
echo -e "${GREEN}Running database migrations...${NC}"
python manage.py migrate

# Collect static files
echo -e "${GREEN}Collecting static files...${NC}"
python manage.py collectstatic --noinput

# Create superuser if not exists
echo -e "${GREEN}Checking for superuser...${NC}"
python -c "
from django.contrib.auth import get_user_model
User = get_user_model()
if not User.objects.filter(is_superuser=True).exists():
    print('  No superuser found. Run: python manage.py createsuperuser')
else:
    print('  Superuser exists')
"

echo ""
echo -e "${GREEN}=========================================="
echo "  Server Startup"
echo "==========================================${NC}"
echo ""
echo "Django development server: http://localhost:8000"
echo "React development server:  http://localhost:3000"
echo ""
echo "To start both servers:"
echo ""
echo "Terminal 1 (Django):"
echo "  source .venv/bin/activate && python manage.py runserver"
echo ""
echo "Terminal 2 (React):"
echo "  cd frontend && npm install && npm run dev"
echo ""
echo "Or use the combined command (requires tmux or similar):"
echo "  ./startup.sh combined"
echo ""

# Keep script running or exit for manual start
if [ "$1" = "combined" ]; then
    echo -e "${YELLOW}Starting combined server...${NC}"
    # Start Django in background and then start React
    python manage.py runserver &
    DJANGO_PID=$!

    cd frontend
    npm install 2>/dev/null || true
    npm run dev

    # Cleanup on exit
    kill $DJANGO_PID 2>/dev/null || true
fi
