"""
Client factory for SQL (MySQL/MariaDB compatible).
"""

from typing import Any

from app.agents.tools.factories.base import ClientFactory
from app.sources.client.sql.sql import SQLClient


class SQLClientFactory(ClientFactory):
	"""Factory for creating SQL clients from toolset configuration."""

	async def create_client(  # type: ignore[override]
		self,
		config_service: object,
		logger,
		toolset_config: dict[str, Any],
		state=None,
	) -> SQLClient:
		"""Create SQL client instance from toolset configuration."""
		return await SQLClient.build_from_toolset(
			toolset_config=toolset_config,
			logger=logger,
			config_service=config_service,
		)
