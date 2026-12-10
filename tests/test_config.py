"""Edge cases for config.load_settings: env file merge rules, defaults and value parsing.

Every test passes an explicit environ dict (or monkeypatches os.environ), so the real
environment and the real ytdl.env are never read.
"""
from pathlib import Path

import pytest

from config import load_settings


def _missing_env(tmp_path) -> dict:
    return {"YTDL_ENV_FILE": str(tmp_path / "no-such.env")}


def _write_env(tmp_path, raw: bytes, name="ytdl.env") -> Path:
    p = tmp_path / name
    p.write_bytes(raw)
    return p


def test_defaults_when_nothing_is_set(tmp_path):
    s = load_settings(tmp_path, _missing_env(tmp_path))
    assert s.host == "0.0.0.0"
    assert s.port == 9100
    assert s.download_dir == Path(r"D:\Storage\Ytdl")
    assert s.fallback_dir == tmp_path / "downloads"
    assert s.max_parallel == 2
    assert s.keep_days == 7.0
    assert s.max_items == 30
    assert s.cookies_file == str(tmp_path / "cookies.txt")
    assert s.deno_path == "" and s.ffmpeg_path == ""
    assert s.update_on_start is True
    assert s.log_file == str(tmp_path / "ytdl.log")
    assert s.whisper_url == "http://127.0.0.1:9000"
    assert s.whisper_api_key == "" and s.whisper_formats == ""


def test_settings_is_frozen(tmp_path):
    s = load_settings(tmp_path, _missing_env(tmp_path))
    with pytest.raises(Exception):
        s.port = 1  # frozen dataclass: nobody may change settings after start-up


def test_env_file_fills_missing_keys_and_environ_wins(tmp_path):
    env_file = _write_env(tmp_path, b"PORT=9200\nHOST=10.0.0.5\n")
    environ = {"YTDL_ENV_FILE": str(env_file), "PORT": "9300"}
    s = load_settings(tmp_path, environ)
    assert s.port == 9300          # already in environ: env wins
    assert s.host == "10.0.0.5"    # only in the file: file is used


def test_env_file_values_are_written_into_environ_with_setdefault(tmp_path):
    env_file = _write_env(tmp_path, b"MAX_ITEMS=5\n")
    environ = {"YTDL_ENV_FILE": str(env_file), "MAX_ITEMS": "9"}
    load_settings(tmp_path, environ)
    assert environ["MAX_ITEMS"] == "9"  # setdefault never overwrites


def test_crlf_and_utf8_bom_are_handled(tmp_path):
    raw = b"\xef\xbb\xbfPORT=9201\r\nHOST=127.0.0.2\r\n"
    env_file = _write_env(tmp_path, raw)
    s = load_settings(tmp_path, {"YTDL_ENV_FILE": str(env_file)})
    assert s.port == 9201
    assert s.host == "127.0.0.2"


def test_comments_blank_lines_and_lines_without_equals_are_skipped(tmp_path):
    raw = b"# PORT=1\n\n   \nNOT A SETTING\nHOST=10.1.1.1\n"
    env_file = _write_env(tmp_path, raw)
    environ = {"YTDL_ENV_FILE": str(env_file)}
    s = load_settings(tmp_path, environ)
    assert s.port == 9100
    assert s.host == "10.1.1.1"
    assert "NOT A SETTING" not in environ


def test_spaces_around_key_and_value_are_stripped(tmp_path):
    env_file = _write_env(tmp_path, b"  HOST  =  10.2.2.2  \n")
    s = load_settings(tmp_path, {"YTDL_ENV_FILE": str(env_file)})
    assert s.host == "10.2.2.2"


def test_value_keeps_inner_equals_signs(tmp_path):
    env_file = _write_env(tmp_path, b"WHISPER_API_KEY=abc=def==\n")
    s = load_settings(tmp_path, {"YTDL_ENV_FILE": str(env_file)})
    assert s.whisper_api_key == "abc=def=="


def test_surrounding_double_quotes_are_removed_and_paths_with_spaces_kept(tmp_path):
    env_file = _write_env(tmp_path, 'DOWNLOAD_DIR="E:\\My Storage\\Ytdl"\n'.encode("utf-8"))
    s = load_settings(tmp_path, {"YTDL_ENV_FILE": str(env_file)})
    assert s.download_dir == Path(r"E:\My Storage\Ytdl")


def test_cyrillic_value_in_env_file_is_read_as_utf8(tmp_path):
    env_file = _write_env(tmp_path, "DOWNLOAD_DIR=D:\\Хранилище\\Ytдл\n".encode("utf-8"))
    s = load_settings(tmp_path, {"YTDL_ENV_FILE": str(env_file)})
    assert s.download_dir == Path("D:\\Хранилище\\Ytдл")


def test_empty_value_in_file_is_an_empty_string_and_hides_whisper(tmp_path):
    env_file = _write_env(tmp_path, b"WHISPER_URL=\n")
    s = load_settings(tmp_path, {"YTDL_ENV_FILE": str(env_file)})
    assert s.whisper_url == ""


def test_whisper_url_trailing_slashes_are_stripped(tmp_path):
    s = load_settings(tmp_path, {**_missing_env(tmp_path), "WHISPER_URL": "http://h:9000///"})
    assert s.whisper_url == "http://h:9000"


def test_whisper_url_with_path_keeps_path(tmp_path):
    s = load_settings(tmp_path, {**_missing_env(tmp_path), "WHISPER_URL": "http://h:9000/api/"})
    assert s.whisper_url == "http://h:9000/api"


@pytest.mark.parametrize("raw, expected", [("1", True), ("0", False), ("true", False), ("", False), ("yes", False)])
def test_update_on_start_only_literal_1_is_true(tmp_path, raw, expected):
    # Only the exact string "1" enables the start-up update (documented quirk).
    s = load_settings(tmp_path, {**_missing_env(tmp_path), "UPDATE_ON_START": raw})
    assert s.update_on_start is expected


def test_keep_days_zero_and_fraction(tmp_path):
    assert load_settings(tmp_path, {**_missing_env(tmp_path), "KEEP_DAYS": "0"}).keep_days == 0.0
    assert load_settings(tmp_path, {**_missing_env(tmp_path), "KEEP_DAYS": "0.5"}).keep_days == 0.5


@pytest.mark.parametrize("key, bad", [("PORT", "abc"), ("PORT", ""), ("MAX_PARALLEL", "two"),
                                      ("KEEP_DAYS", "week"), ("MAX_ITEMS", "1.5")])
def test_non_numeric_values_raise_value_error(tmp_path, key, bad):
    with pytest.raises(ValueError):
        load_settings(tmp_path, {**_missing_env(tmp_path), key: bad})


def test_missing_env_file_is_not_an_error(tmp_path):
    s = load_settings(tmp_path, {"YTDL_ENV_FILE": str(tmp_path / "absent" / "ytdl.env")})
    assert s.port == 9100


def test_env_file_directory_with_same_name_is_ignored(tmp_path):
    (tmp_path / "ytdl.env").mkdir()  # is_file() is False, so no read attempt
    s = load_settings(tmp_path, {})
    assert s.port == 9100


def test_ytdl_env_file_variable_overrides_base_dir_file(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    (base / "ytdl.env").write_bytes(b"PORT=1111\n")
    other = _write_env(tmp_path, b"PORT=2222\n", name="other.env")
    assert load_settings(base, {}).port == 1111
    assert load_settings(base, {"YTDL_ENV_FILE": str(other)}).port == 2222


def test_base_dir_with_spaces_and_cyrillic_is_used_for_default_paths(tmp_path):
    base = tmp_path / "My Projects" / "ytdl-сервер"
    base.mkdir(parents=True)
    s = load_settings(base, {"YTDL_ENV_FILE": str(base / "none.env")})
    assert s.fallback_dir == base / "downloads"
    assert s.cookies_file == str(base / "cookies.txt")


def test_default_environ_is_os_environ(tmp_path, monkeypatch):
    monkeypatch.setenv("YTDL_ENV_FILE", str(tmp_path / "none.env"))
    monkeypatch.setenv("PORT", "9555")
    assert load_settings(tmp_path).port == 9555
