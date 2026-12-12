from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from services.api.tests.integration.test_semantic_map import _principal, _seed_course
from study_agent.config import AppMode, Settings
from study_agent.identity.principal import LocalPrincipalProvider
from study_agent.infrastructure.db.migrations import upgrade_database
from study_agent.infrastructure.db.session import Database
from study_agent.main import create_app
from study_agent.modules.semantic_map import SemanticMapRepository, SemanticMapService
from study_agent.storage.local import LocalStorage

pytestmark = pytest.mark.integration


def _settings(database_url: str, root: Path) -> Settings:
    return Settings(
        app_mode=AppMode.TEST,
        database_url=SecretStr(database_url),
        local_storage_root=root,
        lexical_index_root=root / "lexical",
    )


async def test_semantic_map_api_returns_published_points_and_hides_other_principals(
    test_database_url: str,
    tmp_path: Path,
) -> None:
    await upgrade_database(test_database_url)
    database = Database(test_database_url)
    owner = _principal("local-user")
    course_id, model, chunk_ids = await _seed_course(database, owner)
    await SemanticMapService(SemanticMapRepository(database)).build_course_map(
        owner,
        course_id,
        model=model,
    )
    app = create_app(
        settings=_settings(test_database_url, tmp_path),
        database=database,
        storage=LocalStorage(tmp_path),
        principal_provider=LocalPrincipalProvider(),
    )
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            response = await client.get(f"/api/v1/courses/{course_id}/semantic-map")
            missing = await client.get("/api/v1/courses/not-visible/semantic-map")

        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ready"
        assert body["point_count"] == 3
        assert {point["chunk_id"] for point in body["points"]} == set(chunk_ids)
        assert missing.status_code == 404
        assert missing.json()["code"] == "RESOURCE_NOT_FOUND"
    finally:
        await database.dispose()
