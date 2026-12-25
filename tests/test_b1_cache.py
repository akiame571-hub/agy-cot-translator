from cot_translator.cache import SegmentCache, cache_key


def test_peek_many_batches_full_keys_without_write_lock_or_usage_changes(work_dir):
    cache = SegmentCache(work_dir)
    writer = SegmentCache(work_dir)
    try:
        keys = [cache_key(str(i), "fp", 2) for i in range(400)]
        result = {"masked_zh": "译文", "beam_used": 4}
        for key in keys:
            cache.put(key, result)
        stats = cache.stats()
        before = cache.db.execute("SELECT hit_count, last_used_at FROM segment_cache").fetchall()
        statements = []
        cache.db.set_trace_callback(statements.append)
        writer.db.execute("BEGIN IMMEDIATE")
        cache.db.execute("PRAGMA query_only=ON")
        misses = [keys[0]._replace(**{field: 4 if field == "beam_mode" else "other"})
                  for field in keys[0]._fields]
        assert cache.peek_many([]) == {}
        hits = cache.peek_many(iter(keys + keys + misses))
        assert hits == {key: dict(result, fallbacks=0, ms=0) for key in keys}
        assert len([s for s in statements if "segment_cache" in s]) <= 3
        assert not any("UPDATE" in s.upper() for s in statements)
        assert cache.db.execute("SELECT hit_count, last_used_at FROM segment_cache").fetchall() == before
        assert cache.stats() == stats and not cache.db.in_transaction
    finally:
        writer.close()
        cache.close()


def test_local_and_external_cache_versions_and_conditional_refinement_clear(work_dir, monkeypatch):
    cache = SegmentCache(work_dir)
    other = SegmentCache(work_dir)
    try:
        initial = cache.data_version()
        key = cache_key("Check.", "fp", 2)
        cache.put(key, {"masked_zh": "检查。", "beam_used": 2})
        assert cache.write_version == 1 and cache.data_version() == initial
        monkeypatch.setattr("cot_translator.cache.time.time_ns", lambda: 123)
        original = cache.save_refined("c", "i", "r", "Check.", None, "校正", "general")
        assert cache.write_version == 2
        newer = other.save_refined("c", "i", "r", "Check.", None, "新校正", "general")
        assert newer["createdAt"] > original["createdAt"]
        assert cache.data_version() != initial and cache.write_version == 2
        cache.clear_refined("c", "i", "r", expected_version=original["createdAt"])
        assert cache.get_refined("c", "i", "r") == newer
        cache.clear_refined("c", "i", "r", expected_version=newer["createdAt"])
        assert cache.get_refined("c", "i", "r") is None and cache.write_version > 2
    finally:
        other.close()
        cache.close()
