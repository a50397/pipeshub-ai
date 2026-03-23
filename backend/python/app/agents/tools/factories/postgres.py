"""
Client factory for PostgreSQL.
"""

from typing import Any

from app.agents.tools.factories.base import ClientFactory
from app.sources.client.postgres.postgres import PostgresClient


class PostgresClientFactory(ClientFactory):
    """Factory for creating PostgreSQL clients from toolset configuration."""

    async def create_client(  # type: ignore[override]
        self,
        config_service: object,
        logger,
        toolset_config: dict[str, Any],
        state=None,
    ) -> PostgresClient:
        """Create PostgresClient instance from toolset configuration."""
        return await PostgresClient.build_from_toolset(
            toolset_config=toolset_config,
            logger=logger,
            config_service=config_service,
        )
