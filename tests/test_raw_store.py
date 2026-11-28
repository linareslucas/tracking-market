import gzip

import pytest

from veille.storage import RawStore


def test_put_is_content_addressed_and_idempotent(tmp_path):
    store = RawStore(tmp_path)
    first = store.put("boamp", b"<xml>hello</xml>")
    second = store.put("boamp", b"<xml>hello</xml>")
    assert first.created and not second.created
    assert first.storage_path == second.storage_path
    assert first.storage_path.startswith(f"boamp/{first.content_hash[:2]}/")
    assert store.get(first.storage_path) == b"<xml>hello</xml>"
    # stored compressed
    assert gzip.decompress((tmp_path / first.storage_path).read_bytes()) == b"<xml>hello</xml>"


def test_different_content_different_blob(tmp_path):
    store = RawStore(tmp_path)
    assert store.put("ted", b"a").content_hash != store.put("ted", b"b").content_hash


@pytest.mark.parametrize("bad", ["", "../etc", "a/b", ".hidden"])
def test_rejects_unsafe_source_names(tmp_path, bad):
    with pytest.raises(ValueError):
        RawStore(tmp_path).put(bad, b"x")


def test_get_rejects_path_traversal(tmp_path):
    with pytest.raises(ValueError):
        RawStore(tmp_path / "root").get("../outside.gz")
