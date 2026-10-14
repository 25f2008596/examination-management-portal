
import os

from flask import Flask
from models import db


def create_app():
    app = Flask(__name__)

    os.makedirs(app.instance_path, exist_ok=True)

    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///emp.db"
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

    db.init_app(app)

    @app.route("/")
    def home():
        return "Examination Management Portal is running."

    return app


app = create_app()


if __name__ == "__main__":
    app.run(debug=True)
