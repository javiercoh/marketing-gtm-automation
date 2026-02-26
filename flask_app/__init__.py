import json
import os

from flask import Flask


def _load_local_settings() -> None:
    """Load env vars from local.settings.json if they aren't already set.

    Azure Functions does this automatically, but when running Flask
    standalone (``flask run``) we need to do it ourselves.
    """
    settings_path = os.path.join(
        os.path.dirname(os.path.dirname(__file__)), "local.settings.json"
    )
    if not os.path.isfile(settings_path):
        return
    with open(settings_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    for key, value in data.get("Values", {}).items():
        os.environ.setdefault(key, value)


def create_app():
    _load_local_settings()

    app = Flask(__name__)
    app.secret_key = "change-me-in-production"

    from . import routes
    routes.register_routes(app)

    return app
