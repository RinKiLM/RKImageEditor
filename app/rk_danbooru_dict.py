"""Static Danbooru tag vocabulary, bilingual comic retrieval, normalization, and auditing. No GUI imports."""
from __future__ import annotations

import csv
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Iterable

import rk_paths

TAGGER_CSV = rk_paths.BASE / 'models/taggers/wd-swinv2-tagger-v3/selected_tags.csv'
BUILTIN_ZH_JSON = rk_paths.BASE / 'assets/comic_danbooru_zh.json'


def custom_zh_json_path() -> Path:
    return rk_paths.BASE / 'runtime/comics/custom_tags_zh.json'


@lru_cache(maxsize=1)
def load_vocab() -> dict[str, dict]:
    """Load the bundled WD v3 Danbooru tag CSV (~10,861 tags with post counts)."""
    vocab: dict[str, dict] = {}
    if not TAGGER_CSV.is_file():
        return vocab
    try:
        with TAGGER_CSV.open(encoding='utf-8', newline='') as f:
            for row in csv.DictReader(f):
                name = str(row.get('name') or '').strip()
                if not name or row.get('category') == '9':
                    continue
                try:
                    count = int(row.get('count') or 0)
                except ValueError:
                    count = 0
                vocab[name] = {
                    'raw': name,
                    'tag': name.replace('_', ' '),
                    'category': str(row.get('category') or '0'),
                    'count': count,
                }
    except OSError:
        return {}
    return vocab


def _read_zh_file(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


@lru_cache(maxsize=1)
def _load_builtin_zh() -> dict:
    return _read_zh_file(BUILTIN_ZH_JSON)


def load_zh_bundle() -> tuple[list[dict], dict[str, str]]:
    """Return merged (entries, synonyms) from builtin JSON plus optional user custom_tags_zh.json."""
    entries: list[dict] = []
    synonyms: dict[str, str] = {}
    for src in (_load_builtin_zh(), _read_zh_file(custom_zh_json_path())):
        for group in src.get('groups') or []:
            if not isinstance(group, dict):
                continue
            gname = str(group.get('name') or '')
            for item in group.get('entries') or []:
                if not isinstance(item, dict):
                    continue
                zh_list = [str(z).strip() for z in (item.get('zh') or []) if str(z).strip()]
                tags = [str(t).strip().replace(' ', '_') for t in (item.get('tags') or []) if str(t).strip()]
                if zh_list and tags:
                    entries.append({'group': gname, 'zh': zh_list, 'tags': tags})
        for k, v in (src.get('synonyms') or {}).items():
            ks = str(k).strip().lower()
            vs = str(v).strip()
            if ks and vs:
                synonyms[ks] = vs
    return entries, synonyms


def vocab_stats() -> dict:
    vocab = load_vocab()
    entries, synonyms = load_zh_bundle()
    return {
        'vocab_count': len(vocab),
        'zh_entries': len(entries),
        'synonym_count': len(synonyms),
        'csv_available': TAGGER_CSV.is_file(),
    }


def retrieve_candidates(zh_text: str, limit: int = 18) -> list[dict]:
    """Retrieve high-relevance Danbooru tags for a single panel's Chinese description.

    Matches against bilingual comic entries, ranks by match strength and Danbooru post count,
    and prefers tags verified present in selected_tags.csv.
    """
    text = str(zh_text or '').strip()
    if not text:
        return []
    text_low = text.lower()
    vocab = load_vocab()
    entries, _ = load_zh_bundle()

    scored: dict[str, dict] = {}
    for entry in entries:
        matched_terms = [z for z in entry['zh'] if z.lower() in text_low]
        if not matched_terms:
            continue
        best_term = max(matched_terms, key=len)
        term_weight = len(best_term) * 10 + len(matched_terms) * 4
        for idx, raw_tag in enumerate(entry['tags']):
            info = vocab.get(raw_tag)
            in_vocab = info is not None
            count = info['count'] if info else 0
            # First tag in an entry gets slight priority boost.
            score = term_weight + (6 if idx == 0 else 0) + (50 if in_vocab else 0)
            prev = scored.get(raw_tag)
            if prev is None or (score, count) > (prev['score'], prev['count']):
                scored[raw_tag] = {
                    'raw': raw_tag,
                    'tag': raw_tag.replace('_', ' '),
                    'count': count,
                    'in_vocab': in_vocab,
                    'matched_zh': best_term,
                    'group': entry['group'],
                    'score': score,
                }

    # Prefer verified CSV tags when CSV is available.
    items = list(scored.values())
    if vocab:
        verified = [x for x in items if x['in_vocab']]
        if verified:
            items = verified
    items.sort(key=lambda x: (-x['score'], -x['count'], x['tag']))
    return items[:max(1, int(limit))]


def search_tags(query: str, limit: int = 30) -> list[dict]:
    """Search Danbooru tags by Chinese keyword or English substring for UI quick-insert."""
    q = str(query or '').strip()
    if not q:
        return []
    q_low = q.lower()
    vocab = load_vocab()
    entries, _ = load_zh_bundle()

    results: dict[str, dict] = {}

    # 1. Chinese bilingual match
    for entry in entries:
        matched = [z for z in entry['zh'] if q_low in z.lower() or z.lower() in q_low]
        if not matched:
            continue
        label_zh = ' / '.join(entry['zh'][:3])
        for raw_tag in entry['tags']:
            info = vocab.get(raw_tag)
            count = info['count'] if info else 0
            results[raw_tag] = {
                'raw': raw_tag,
                'tag': raw_tag.replace('_', ' '),
                'count': count,
                'in_vocab': info is not None,
                'zh_hint': label_zh,
                'priority': 2,
            }

    # 2. English match across full 10k+ CSV
    q_under = q_low.replace(' ', '_')
    if re.search(r'[a-z0-9]', q_low):
        for raw_tag, info in vocab.items():
            if q_under in raw_tag or q_low in info['tag']:
                prio = 3 if (raw_tag.startswith(q_under) or info['tag'].startswith(q_low)) else 1
                prev = results.get(raw_tag)
                if prev is None:
                    results[raw_tag] = {
                        'raw': raw_tag,
                        'tag': info['tag'],
                        'count': info['count'],
                        'in_vocab': True,
                        'zh_hint': '',
                        'priority': prio,
                    }
                else:
                    prev['priority'] = max(prev['priority'], prio)

    ranked = sorted(results.values(), key=lambda x: (-x['priority'], -x['count'], x['tag']))
    return ranked[:max(1, int(limit))]


def _strip_weight_wrapper(token: str) -> tuple[str, str, str]:
    """Preserve NAI V4/V5 weight syntax like `1.2::tag ::` while exposing core tag text."""
    m = re.match(r'^(-?\d+(?:\.\d+)?::\s*)(.+?)(\s*::)$', token)
    if m:
        return m.group(1), m.group(2).strip(), m.group(3)
    return '', token.strip(), ''


def split_prompt_tags(raw: str) -> list[str]:
    text = str(raw or '').strip()
    if not text:
        return []
    return [part.strip() for part in re.split(r'[,，\n]+', text) if part.strip()]


def normalize_tags_text(raw: str, *, exclude_tags: Iterable[str] = ()) -> str:
    """Clean, normalize synonyms against Danbooru vocab, deduplicate, and optionally drop base tags."""
    vocab = load_vocab()
    _, synonyms = load_zh_bundle()
    excluded = {t.strip().lower().replace('_', ' ') for t in (exclude_tags or ()) if str(t).strip()}

    seen: set[str] = set()
    cleaned: list[str] = []
    for part in split_prompt_tags(raw):
        # Remove Midjourney CLI flags if any leaked
        part = re.sub(r'--[a-zA-Z]+\s*\S*', '', part).strip()
        if not part:
            continue
        prefix, core, suffix = _strip_weight_wrapper(part)
        if not core:
            continue
        # Keep dialogue blocks untouched
        if re.match(r'^(?:White speech bubble|Rectangular narration box)\s*:', core, re.I):
            cleaned.append(part)
            continue

        norm_space = re.sub(r'\s+', ' ', core.replace('_', ' ')).strip()
        low = norm_space.lower()

        if low in synonyms:
            norm_space = synonyms[low]
            low = norm_space.lower()

        if vocab and low.replace(' ', '_') not in vocab:
            if low.endswith('s') and low[:-1].replace(' ', '_') in vocab:
                norm_space = low[:-1]
                low = norm_space
            elif (low + 's').replace(' ', '_') in vocab:
                norm_space = low + 's'
                low = norm_space

        if low in excluded or low in seen:
            continue
        seen.add(low)
        cleaned.append(f'{prefix}{norm_space}{suffix}')
    return ', '.join(cleaned)


def audit_tags_text(raw: str) -> dict:
    """Audit a comma-separated tag string against the static Danbooru vocabulary."""
    vocab = load_vocab()
    matched: list[str] = []
    unmatched: list[str] = []
    items: list[dict] = []

    for part in split_prompt_tags(raw):
        _, core, _ = _strip_weight_wrapper(part)
        if not core:
            continue
        if re.match(r'^(?:Panel\s*\d+|White speech bubble|Rectangular narration box)', core, re.I):
            continue
        low = re.sub(r'\s+', ' ', core.replace('_', ' ')).strip().lower()
        if low in ('no text',):
            continue
        key = low.replace(' ', '_')
        info = vocab.get(key)
        in_vocab = info is not None
        items.append({'tag': low, 'in_vocab': in_vocab, 'count': info['count'] if info else 0})
        if in_vocab:
            if low not in matched:
                matched.append(low)
        else:
            if low not in unmatched:
                unmatched.append(low)

    total = len(matched) + len(unmatched)
    hit_rate = round(len(matched) / total * 100.0, 1) if total else 0.0
    return {
        'items': items,
        'matched': matched,
        'unmatched': unmatched,
        'total': total,
        'hit_rate': hit_rate,
    }
