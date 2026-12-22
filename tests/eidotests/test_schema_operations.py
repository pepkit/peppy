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
