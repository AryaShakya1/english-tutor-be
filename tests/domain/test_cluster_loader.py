"""Reading a cluster file and serving one cluster per day (TC-C02, TC-C14)."""
import json

import pytest

from app.domain.clock import day_number_of, npt_day_number
from app.domain.words import ClusterFileError, cluster_on, load_clusters
from datetime import UTC, datetime, timedelta, timezone

from tests.domain.factories import RELATIONS, cluster, cluster_json


def write(tmp_path, **over):
    data = {
        "startDate": "2026-12-01",
        "relationTypes": list(RELATIONS),
        "clusters": [cluster_json("c1", "adapt", ("adept", "merit")), cluster_json("c2", "grasp", ("solve",))],
    }
    data.update(over)
    data = {k: v for k, v in data.items() if v is not None}
    path = tmp_path / "clusters.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_a_valid_file_is_read_with_its_start_date_as_a_nepal_day(tmp_path):  # TC-C02
    loaded = load_clusters(write(tmp_path))
    nepal_midnight = datetime(2026, 12, 1, tzinfo=timezone(timedelta(hours=5, minutes=45)))
    assert day_number_of(loaded.start_date) == npt_day_number(nepal_midnight) == 20788
    assert loaded.relation_types == RELATIONS
    assert [c.id for c in loaded.clusters] == ["c1", "c2"]
    assert [r.entry.word for r in loaded.clusters[0].related] == ["adept", "merit"]


@pytest.mark.parametrize("bad", ["2026-13-40", "tomorrow", "", 20788, None])
def test_a_bad_or_missing_start_date_is_refused_by_name(tmp_path, bad):  # TC-C02
    with pytest.raises(ClusterFileError, match="startDate"):
        load_clusters(write(tmp_path, startDate=bad))


def test_other_structural_problems_are_refused(tmp_path):
    with pytest.raises(ClusterFileError, match="relationTypes"):
        load_clusters(write(tmp_path, relationTypes="synonym"))
    with pytest.raises(ClusterFileError, match="clusters"):
        load_clusters(write(tmp_path, clusters="nope"))
    with pytest.raises(ClusterFileError, match="cannot read"):
        load_clusters(tmp_path / "missing.json")


def test_one_cluster_is_served_per_day_in_file_order():  # TC-C14
    cs = [cluster(f"c{i}", w) for i, w in enumerate(["adapt", "grasp", "merit"])]
    start = 20788
    assert [cluster_on(cs, start, start + i).id for i in range(3)] == ["c0", "c1", "c2"]
    assert cluster_on(cs, start, start - 1) is None
    assert cluster_on(cs, start, start + 3) is None


def test_appending_clusters_never_changes_a_published_day():  # TC-C14
    cs = [cluster(f"c{i}", w) for i, w in enumerate(["adapt", "grasp", "merit"])]
    start = 20788
    before = [cluster_on(cs, start, d) for d in range(start - 2, start + 6)]
    longer = cs + [cluster(f"c{i}", w) for i, w in enumerate(["solve", "vivid"], start=3)]
    after = [cluster_on(longer, start, d) for d in range(start - 2, start + 6)]
    for d, (b, a) in enumerate(zip(before, after, strict=True)):
        if b is not None:
            assert a == b, f"day offset {d - 2} changed"
    assert after[start + 3 - (start - 2)].id == "c3"  # the new days are served after the old ones
