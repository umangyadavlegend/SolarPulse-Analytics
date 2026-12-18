"""Run the SolarPulse Analytics web application.

Local:      python run_web.py            (http://localhost:5000)
Production: gunicorn run_web:app         (Linux host, see DEPLOYMENT.md)
            waitress-serve run_web:app   (Windows)
"""
import os

from webapp import create_app

app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")))
