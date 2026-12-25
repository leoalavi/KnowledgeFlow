"""Lambda entry point for API Gateway. Needs the ``aws`` extra, which installs Mangum."""

from mangum import Mangum

from knowledgeflow.api.app import app_from_environment

handler = Mangum(app_from_environment(), lifespan="off")
