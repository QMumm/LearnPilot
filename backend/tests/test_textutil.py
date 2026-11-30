"""Text utilities: sentence splitting, keyword mining, normalisation, BM25."""

from __future__ import annotations

from app.services.textutil import (
    bm25_scores,
    bigram_tokens,
    extract_terms,
    keyword_overlap,
    normalize_answer,
    split_sentences,
    stable_seed,
    truncate,
)


def test_split_sentences_handles_chinese_punctuation() -> None:
    text = "线性表是最基本的数据结构。链表通过指针连接节点！时间复杂度决定算法优劣？"
    sentences = split_sentences(text)
    assert len(sentences) == 3
    assert sentences[0].startswith("线性表")


def test_extract_terms_finds_repeated_phrases() -> None:
    text = (
        "二叉搜索树的查找效率较高。二叉搜索树的插入需要保持有序性。"
        "二叉搜索树的删除分为三种情况。红黑树是二叉搜索树的变体。"
    )
    terms = extract_terms(text, top_n=5)
    assert any("二叉搜索树" in term for term in terms)
    assert all(len(term) >= 2 for term in terms)


def test_normalize_answer_unifies_width_case_and_punct() -> None:
    assert normalize_answer(" Ｏ（n log n） ") == normalize_answer("o(nlogn)")
    assert normalize_answer("Hello, World!") == "helloworld"


def test_keyword_overlap_counts_partial_hits() -> None:
    hits, total = keyword_overlap("哈希表通过散列函数定位元素", ["哈希表", "散列函数", "红黑树"])
    assert (hits, total) == (2, 3)


def test_bm25_ranks_matching_document_first() -> None:
    docs = [
        ("d1", bigram_tokens("哈希表通过散列函数定位元素，冲突用链地址法解决")),
        ("d2", bigram_tokens("二叉树的前序遍历顺序是根左右")),
        ("d3", bigram_tokens("进程调度算法包含时间片轮转")),
    ]
    scores = bm25_scores(bigram_tokens("散列函数冲突怎么解决"), docs)
    assert scores
    assert max(scores, key=scores.get) == "d1"


def test_stable_seed_is_deterministic() -> None:
    assert stable_seed("exam", "single") == stable_seed("exam", "single")
    assert stable_seed("exam", "single") != stable_seed("exam", "fill")


def test_truncate_respects_limit() -> None:
    assert truncate("abcdef", 4) == "abc…"
    assert truncate("abc", 4) == "abc"
