from app.resources import collect_top_consumers, rank_top_consumers


def test_should_rank_top_three_consumers_by_cpu_or_memory_share():
    # Precondition.
    rows = [
        {"id": "aaa", "name": "idle", "cpu_percent": 1.0, "memory_bytes": 100, "memory_percent": 1.0},
        {"id": "bbb", "name": "cpu-hog", "cpu_percent": 300.0, "memory_bytes": 500, "memory_percent": 5.0},
        {"id": "ccc", "name": "ram-hog", "cpu_percent": 2.0, "memory_bytes": 900, "memory_percent": 30.0},
        {"id": "ddd", "name": "medium", "cpu_percent": 60.0, "memory_bytes": 400, "memory_percent": 10.0},
    ]

    # Under test.
    top = rank_top_consumers(rows, cores=4, limit=3)

    # Postcondition: cpu-hog (75% of host CPU) > ram-hog (30%) > medium (15%).
    assert [c["name"] for c in top] == ["cpu-hog", "ram-hog", "medium"]
    assert "idle" not in [c["name"] for c in top]


def test_should_parse_and_cache_docker_stats_fetches():
    # Precondition.
    calls = []
    lines = [
        '{"ID":"abc123","Name":"plex","CPUPerc":"304.03%","MemUsage":"666.1MiB / 30.46GiB","MemPerc":"2.14%"}',
        '{"ID":"def456","Name":"shoko","CPUPerc":"0.15%","MemUsage":"1.042GiB / 30.46GiB","MemPerc":"3.42%"}',
    ]

    def fake_fetch():
        calls.append(1)
        from app.resources import _parse_docker_stats_line

        return [_parse_docker_stats_line(line) for line in lines]

    # Under test.
    first = collect_top_consumers(cores=12, limit=1, cache_ttl=0, fetcher=fake_fetch)
    second = collect_top_consumers(cores=12, limit=2, cache_ttl=0, fetcher=fake_fetch)

    # Postcondition.
    assert [c["name"] for c in first] == ["plex"]
    assert [c["name"] for c in second] == ["plex", "shoko"]
    assert second[1]["memory_bytes"] == int(1.042 * 1024 ** 3)
    assert len(calls) == 2
