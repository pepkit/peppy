import pytest
from yaml import safe_load

from peppy.eido.schema import read_schema


class TestSchemaReading:
    def test_imports_file_schema(self, schema_imports_file_path):
        s = read_schema(schema_imports_file_path)
        assert isinstance(s, list)
        assert len(s) == 2

    def test_imports_dict_schema(self, schema_imports_file_path):
        with open(schema_imports_file_path, "r") as f:
            s = read_schema(safe_load(f))
        assert isinstance(s, list)
        assert len(s) == 2

    def test_relative_import_in_a_remote_schema(self, monkeypatch):
        remote = {
            "https://x.test/a/main.yaml": {"imports": ["../b/base.yaml"]},
            "https://x.test/b/base.yaml": {"description": "base"},
        }
        monkeypatch.setattr("peppy.eido.schema.load_yaml", remote.__getitem__)
        assert read_schema("https://x.test/a/main.yaml")[0]["description"] == "base"

    def test_remote_schema_is_downloaded_once(self, monkeypatch):
        downloads = []

        def download(url):
            downloads.append(url)
            return {"properties": {"samples": {}}}

        monkeypatch.setattr("peppy.eido.schema.load_yaml", download)
        clock = [1000.0]
        monkeypatch.setattr("peppy.eido.schema.time.monotonic", lambda: clock[0])
        url = "https://x.test/once.yaml"

        read_schema(url)[0]["properties"].clear()
        # Reused, and not changed by what the first caller did to its copy
        assert read_schema(url)[0] == {"properties": {"samples": {}}}
        assert len(downloads) == 1

        clock[0] += 3600
        read_schema(url)
        assert len(downloads) == 2

    def test_a_page_that_is_not_a_schema_is_not_reused(self, monkeypatch):
        pages = ["Down for maintenance", {"properties": {}}]
        monkeypatch.setattr("peppy.eido.schema.load_yaml", lambda url: pages.pop(0))
        url = "https://x.test/recovers.yaml"
        with pytest.raises(TypeError):
            read_schema(url)
        assert read_schema(url) == [{"properties": {}}]
