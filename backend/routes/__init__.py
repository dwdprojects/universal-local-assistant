"""Registrasi seluruh Flask Blueprint untuk Universal Local Coding Assistant."""

from __future__ import annotations

from typing import Any

from flask import Flask, current_app, jsonify


def get_ula() -> dict[str, Any]:
    """Mengambil kontainer komponen layanan aktif dari `app.extensions['ula']`."""
    return current_app.extensions["ula"]


def register_all_blueprints(app: Flask) -> None:
    """Mendaftarkan seluruh Blueprint domain dan error handler standar JSON."""
    from routes.agent_routes import agent_bp
    from routes.brain_os_routes import brain_os_bp
    from routes.core_routes import core_bp
    from routes.learning_sync_routes import learning_sync_bp

    app.register_blueprint(core_bp)
    app.register_blueprint(brain_os_bp)
    app.register_blueprint(agent_bp)
    app.register_blueprint(learning_sync_bp)

    @app.errorhandler(404)
    def not_found(_err: Any) -> Any:
        return (
            jsonify(
                {
                    "status": "error",
                    "error": "Endpoint tidak ditemukan.",
                    "available_endpoints": [
                        "GET /health",
                        "POST /chat",
                        "POST /execute",
                        "POST /learn",
                        "POST /learn/url",
                        "POST /active-learning/export",
                        "POST /learning/export-dataset",
                        "GET /languages",
                        "GET /templates",
                        "POST /generate",
                        "POST /sync",
                        "POST /sync/pull-remote",
                        "GET /pc-index/status",
                        "POST /pc-index/scan",
                        "GET /pc-index/search",
                        "POST /brain/maintenance",
                        "GET /versions",
                        "GET /whatsnew",
                        "POST /feedback",
                        "GET/POST /eval",
                        "GET /metrics",
                        "POST /promote",
                        "GET /pending",
                        "GET/POST /brain-mode",
                        "GET /learning-report",
                    ],
                }
            ),
            404,
        )

    @app.errorhandler(500)
    def internal_error(err: Any) -> Any:
        return (
            jsonify(
                {
                    "status": "error",
                    "error": f"Terjadi kesalahan internal server: {err}",
                    "solution": "Periksa Output Channel 'Universal Assistant' untuk detail log.",
                }
            ),
            500,
        )

