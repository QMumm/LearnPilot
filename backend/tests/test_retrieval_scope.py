"""Targeted training cannot borrow text from unrelated knowledge points."""

from app.services import retrieval


def test_strict_target_scope_filters_sparse_matches_and_neighbours(monkeypatch):
    docs = [
        {"chunk_id": str(index), "material_id": "source", "material_title": "讲义",
         "ordinal": index, "heading": "知识点", "text": "栈与队列的访问顺序。",
         "tokens": ["访问", "顺序"], "kp_ids": [kp_id], "kp_names": [kp_id]}
        for index, kp_id in enumerate(["other", "target", "other", "other"])
    ]
    monkeypatch.setattr(retrieval, "_load_docs", lambda _subject: docs)
    chunks = retrieval.search_chunks(
        "subject", "访问顺序", top_k=8, kp_ids=["target"], strict_kp=True,
    )
    assert [chunk.chunk_id for chunk in chunks] == ["1"]
    assert retrieval.search_chunks("subject", "访问顺序", kp_ids=["missing"], strict_kp=True) == []
    assert retrieval.search_chunks("subject", "访问顺序", kp_ids=[], strict_kp=True) == []
    # Existing broad retrieval may still supplement a sparse target selection.
    assert len(retrieval.search_chunks("subject", "访问顺序", top_k=8, kp_ids=["target"])) > 1


def test_strict_target_scope_also_respects_selected_materials(monkeypatch):
    docs = [
        {"chunk_id": material_id, "material_id": material_id, "material_title": material_id,
         "ordinal": 0, "heading": "栈", "text": "栈遵循后进先出。", "tokens": ["后进", "先出"],
         "kp_ids": ["target"], "kp_names": ["栈"]}
        for material_id in ("selected", "unselected")
    ]
    monkeypatch.setattr(retrieval, "_load_docs", lambda _subject: docs)
    chunks = retrieval.search_chunks(
        "subject", "后进先出", kp_ids=["target"], material_ids=["selected"], strict_kp=True,
    )
    assert [chunk.material_id for chunk in chunks] == ["selected"]
