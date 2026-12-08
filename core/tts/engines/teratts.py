"""
core/tts/engines/teratts.py — Адаптер рушія TeraTTS (VITS) та швидкого завантажувача RUAccent SQLite KV.
"""

from __future__ import annotations

import gc
import gzip
import json
import os
import re
import sys
import threading
import types
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from core.lazy_import import lazy_module

np = lazy_module("numpy")
sqlite3 = lazy_module("sqlite3")

from core.i18n import tr
from core.text_normalizer import adapt_text_for_local_tts, format_stress_marks
from core.tts._compat import tm_ns
from core.tts.base import TTSEngineAdapter


class TeraTTSEngine(TTSEngineAdapter):
    engine_id = "teratts"

    def is_installed(self, lang: Optional[str] = None) -> bool:
        mgr = self._manager
        if mgr is None:
            return False
        cur_lang = (lang or mgr._current_lang()).strip().lower()
        if cur_lang != "ru":
            return False
        tm = tm_ns()
        eng_dir = (tm.ENGINES_DIR if tm else mgr._engines_dir) / "teratts"
        return (eng_dir / "ready.marker").exists()

    def is_loaded(self) -> bool:
        return bool(self._manager and self._manager._teratts_model is not None)

    @staticmethod
    def import_ruaccent_fast():
        """Імпортує RUAccent через легкий Rust-токенізатор `tokenizers` без важкого `transformers`."""
        if "ruaccent" in sys.modules:
            from ruaccent import RUAccent
            return RUAccent

        import tokenizers

        class _FastPreTrainedTokenizer:
            def __init__(
                self,
                pad_token="[pad]",
                unk_token="[unk]",
                bos_token="[bos]",
                eos_token="[eos]",
                do_lower_case=False,
                **kw,
            ):
                self.pad_token = pad_token
                self.unk_token = unk_token
                self.bos_token = bos_token
                self.eos_token = eos_token
                self.bos_token_id = self.vocab.get(bos_token, 2)
                self.eos_token_id = self.vocab.get(eos_token, 3)
                self.pad_token_id = self.vocab.get(pad_token, 0)
                self.unk_token_id = self.vocab.get(unk_token, 1)

            @classmethod
            def from_pretrained(cls, path, **kw):
                cfg_p = os.path.join(path, "tokenizer_config.json")
                cfg = json.load(open(cfg_p, encoding="utf-8")) if os.path.exists(cfg_p) else {}
                allowed = ("pad_token", "unk_token", "bos_token", "eos_token", "do_lower_case")
                return cls(
                    vocab_file=os.path.join(path, "vocab.txt"),
                    **{k: cfg[k] for k in allowed if k in cfg},
                )

            def __call__(self, word, return_tensors="np", **kw):
                toks = self._tokenize(word)
                ids = [self._convert_token_to_id(t) for t in toks]
                seq = self.build_inputs_with_special_tokens(ids)
                return {
                    "input_ids": np.array([seq], dtype=np.int64),
                    "attention_mask": np.ones((1, len(seq)), dtype=np.int64),
                    "token_type_ids": np.zeros((1, len(seq)), dtype=np.int64),
                }

        class _FastAutoTokenizerAdapter:
            def __init__(self, path: str):
                self._lock = threading.Lock()
                self._tokenizer = tokenizers.Tokenizer.from_file(os.path.join(path, "tokenizer.json"))
                cfg_p = os.path.join(path, "tokenizer_config.json")
                cfg = json.load(open(cfg_p, encoding="utf-8")) if os.path.exists(cfg_p) else {}
                pad_tok = cfg.get("pad_token") or "[PAD]"
                unk_tok = cfg.get("unk_token") or "[UNK]"
                if isinstance(pad_tok, dict):
                    pad_tok = pad_tok.get("content", "[PAD]")
                if isinstance(unk_tok, dict):
                    unk_tok = unk_tok.get("content", "[UNK]")
                self.pad_token_id = self._tokenizer.token_to_id(pad_tok) or 0
                self.unk_token_id = self._tokenizer.token_to_id(unk_tok) or 0
                tcls = str(cfg.get("tokenizer_class", ""))
                self.model_input_names = cfg.get("model_input_names") or (
                    ["input_ids", "attention_mask"]
                    if ("Roberta" in tcls or "DistilBert" in tcls)
                    else ["input_ids", "token_type_ids", "attention_mask"]
                )
                self._is_wordpiece = type(self._tokenizer.model).__name__ == "WordPiece"

            @classmethod
            def from_pretrained(cls, path, **kw):
                return cls(str(path))

            def convert_ids_to_tokens(self, idx):
                return self._tokenizer.id_to_token(int(idx))

            def convert_tokens_to_string(self, tokens):
                if self._is_wordpiece:
                    return " ".join(tokens).replace(" ##", "")
                ids = [self._tokenizer.token_to_id(t) for t in tokens]
                return self._tokenizer.decode([i if i is not None else self.unk_token_id for i in ids])

            def __call__(
                self,
                text,
                text_pair=None,
                max_length=None,
                truncation=False,
                padding=False,
                return_tensors=None,
                return_offsets_mapping=False,
                return_special_tokens_mask=False,
                **kw,
            ):
                with self._lock:
                    if truncation and max_length:
                        self._tokenizer.enable_truncation(max_length=int(max_length))
                    else:
                        self._tokenizer.no_truncation()
                    is_batch = isinstance(text, (list, tuple))
                    if padding:
                        self._tokenizer.enable_padding(pad_id=self.pad_token_id, length=None)
                    else:
                        self._tokenizer.no_padding()
                    if is_batch:
                        items = list(zip(text, text_pair)) if text_pair is not None else list(text)
                        encs = self._tokenizer.encode_batch(items)
                    else:
                        encs = [self._tokenizer.encode(text, text_pair)]
                out = {
                    "input_ids": np.array([e.ids for e in encs], dtype=np.int64),
                    "attention_mask": np.array([e.attention_mask for e in encs], dtype=np.int64),
                }
                if "token_type_ids" in self.model_input_names:
                    out["token_type_ids"] = np.array([e.type_ids for e in encs], dtype=np.int64)
                if return_offsets_mapping:
                    out["offset_mapping"] = np.array([e.offsets for e in encs], dtype=np.int64)
                if return_special_tokens_mask:
                    out["special_tokens_mask"] = np.array([e.special_tokens_mask for e in encs], dtype=np.int64)
                return out

        shim = types.ModuleType("transformers")
        shim.AutoTokenizer = _FastAutoTokenizerAdapter
        shim.PreTrainedTokenizer = _FastPreTrainedTokenizer

        _SENTINEL = object()
        prev_transformers = sys.modules.get("transformers", _SENTINEL)
        sys.modules["transformers"] = shim
        try:
            from ruaccent import RUAccent
            return RUAccent
        finally:
            if prev_transformers is _SENTINEL:
                sys.modules.pop("transformers", None)
            else:
                sys.modules["transformers"] = prev_transformers

    @staticmethod
    def make_sqlite_kv_dict(db_path: str, overlay: Optional[Dict[str, str]] = None):
        """Повертає потокобезпечний dict-адаптер поверх SQLite WITHOUT ROWID із кешем у пам'яті."""

        class _SqliteKVDict:
            def __init__(self, path: str, ov: Optional[Dict[str, str]] = None) -> None:
                self._lock = threading.Lock()
                self._con = sqlite3.connect(path, check_same_thread=False)
                self._cache: Dict[str, str] = dict(ov or {})

            def __contains__(self, key: str) -> bool:
                if key in self._cache:
                    return True
                with self._lock:
                    row = self._con.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
                if row is None:
                    return False
                self._cache[key] = row[0]
                return True

            def __getitem__(self, key: str) -> str:
                if key in self._cache:
                    return self._cache[key]
                with self._lock:
                    row = self._con.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
                if row is None:
                    raise KeyError(key)
                self._cache[key] = row[0]
                return row[0]

            def get(self, key: str, default: Any = None) -> Any:
                if key in self._cache:
                    return self._cache[key]
                with self._lock:
                    row = self._con.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
                if row is None:
                    return default
                self._cache[key] = row[0]
                return row[0]

            def close(self) -> None:
                try:
                    with self._lock:
                        self._con.close()
                except Exception:
                    pass

        return _SqliteKVDict(db_path, overlay)

    @staticmethod
    def build_sqlite_kv(db_path: Path, pairs_iter) -> None:
        tmp = Path(str(db_path) + ".tmp")
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        con = sqlite3.connect(str(tmp))
        try:
            con.execute("PRAGMA journal_mode=OFF")
            con.execute("PRAGMA synchronous=OFF")
            con.execute("PRAGMA temp_store=MEMORY")
            con.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT) WITHOUT ROWID")
            batch = []
            for k, v in pairs_iter:
                batch.append((k, v))
                if len(batch) >= 50000:
                    con.executemany("INSERT OR REPLACE INTO kv VALUES (?,?)", batch)
                    batch.clear()
            if batch:
                con.executemany("INSERT OR REPLACE INTO kv VALUES (?,?)", batch)
            con.commit()
        finally:
            con.close()
        if db_path.exists():
            db_path.unlink(missing_ok=True)
        os.replace(str(tmp), str(db_path))

    def ensure_sqlite_caches(self, local_dir: Path) -> Tuple[Path, Path]:
        ra_dir = local_dir / "ruaccent"
        db_acc = ra_dir / "accents_cache.sqlite"
        acc_gz = ra_dir / "dictionary" / "accents.json.gz"
        if (not db_acc.exists() or db_acc.stat().st_size == 0) and acc_gz.exists():
            with gzip.open(str(acc_gz)) as f:
                data = json.load(f)
            self.build_sqlite_kv(db_acc, data.items())
            del data

        exp_dir = local_dir / "TeraTTS" / "natasha-g2p-vits" / "exported"
        db_tts = exp_dir / "dict_cache.sqlite"
        dict_txt = exp_dir / "dictionary.txt"
        if (not db_tts.exists() or db_tts.stat().st_size == 0) and dict_txt.exists():
            def _iter_tts():
                with open(str(dict_txt), "r", encoding="utf-8", errors="replace") as f:
                    for line in f:
                        sp = line.split(None, 1)
                        if len(sp) == 2:
                            yield sp[0], " ".join(sp[1].split())

            self.build_sqlite_kv(db_tts, _iter_tts())

        return db_acc, db_tts

    def load_fast(self, local_dir: Path) -> Tuple[Any, Any]:
        """Швидке завантаження RUAccent + TeraTTS (~5-8 с) із збереженням повних словників через SQLite KV."""
        from concurrent.futures import ThreadPoolExecutor

        mgr = self._manager
        with mgr._import_lock:
            RUAccent = self.import_ruaccent_fast()
            from TeraTTS import TTS

        ruaccent_dir = local_dir / "ruaccent"
        ruaccent_dir.mkdir(parents=True, exist_ok=True)
        db_acc, db_tts = self.ensure_sqlite_caches(local_dir)

        dict_dir = ruaccent_dir / "dictionary"
        nn_dir = ruaccent_dir / "nn"
        can_fast_acc = (
            db_acc.exists()
            and db_tts.exists()
            and (dict_dir / "omographs.json.gz").exists()
            and (dict_dir / "yo_words.json.gz").exists()
            and (dict_dir / "yo_homographs.json.gz").exists()
            and (nn_dir / "nn_omograph" / "turbo" / "model.onnx").exists()
        )
        if not can_fast_acc:
            gc_was = gc.isenabled()
            gc.disable()
            try:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    fut_acc = pool.submit(
                        lambda: (lambda a: (a.load(omograph_model_size="turbo", use_dictionary=True, workdir=str(ruaccent_dir)), a)[1])(RUAccent())
                    )
                    fut_tts = pool.submit(
                        lambda: TTS("TeraTTS/natasha-g2p-vits", add_time_to_end=0.8, tokenizer_load_dict=True, save_path=str(local_dir))
                    )
                    return fut_acc.result(), fut_tts.result()
            finally:
                if gc_was:
                    gc.enable()

        acc = RUAccent()
        acc.tiny_mode = False
        acc.workdir = str(ruaccent_dir)
        acc.custom_dict = {}
        acc.accents = self.make_sqlite_kv_dict(str(db_acc), overlay=acc.letters_accent)

        def _load_gz_json(path: Path):
            with gzip.open(str(path)) as f:
                return json.load(f)

        gc_was = gc.isenabled()
        gc.disable()
        try:
            with ThreadPoolExecutor(max_workers=4) as pool:
                f_omog_dict = pool.submit(_load_gz_json, dict_dir / "omographs.json.gz")
                f_yo_dict = pool.submit(_load_gz_json, dict_dir / "yo_words.json.gz")
                f_yoh_dict = pool.submit(_load_gz_json, dict_dir / "yo_homographs.json.gz")
                f_omo = pool.submit(acc.omograph_model.load, str(nn_dir / "nn_omograph" / "turbo"), "CPU")
                f_acc = pool.submit(acc.accent_model.load, str(nn_dir / "nn_accent"), "CPU")
                f_yoh = pool.submit(acc.yo_homograph_model.load, str(nn_dir / "nn_yo_homograph_resolver"), "CPU")
                f_str = pool.submit(acc.stress_usage_predictor.load, str(nn_dir / "nn_stress_usage_predictor"), "CPU")
                f_tts = pool.submit(
                    lambda: TTS("TeraTTS/natasha-g2p-vits", add_time_to_end=0.8, tokenizer_load_dict=False, save_path=str(local_dir))
                )
                acc.omographs = f_omog_dict.result()
                acc.omographs["коса"] = ["к+оса", "кос+а"]
                acc.yo_words = f_yo_dict.result()
                acc.yo_homographs = f_yoh_dict.result()
                f_omo.result()
                f_acc.result()
                f_yoh.result()
                f_str.result()
                tts = f_tts.result()
        finally:
            if gc_was:
                gc.enable()

        tts.tokenizer.dic = self.make_sqlite_kv_dict(str(db_tts))
        return acc, tts

    def load(self, local_dir: Path) -> Tuple[Any, Any]:
        mgr = self._manager
        with mgr._model_lock:
            if mgr._teratts_model is None:
                mgr._teratts_accent, mgr._teratts_model = self.load_fast(local_dir)
            return mgr._teratts_accent, mgr._teratts_model

    def unload(self) -> None:
        mgr = self._manager
        if mgr is not None:
            with mgr._model_lock:
                for obj in (
                    getattr(mgr._teratts_accent, "accents", None),
                    getattr(getattr(mgr._teratts_model, "tokenizer", None), "dic", None),
                ):
                    if obj is not None and hasattr(obj, "close"):
                        try:
                            obj.close()
                        except Exception:
                            pass
                mgr._teratts_accent = None
                mgr._teratts_model = None
                mgr._warmed_models = {item for item in mgr._warmed_models if item[0] != "teratts"}
            gc.collect()
        super().unload()

    def synthesize(self, text: str, voice_id: str, speed: float, **kwargs: Any) -> Tuple[np.ndarray, int]:
        mgr = self._manager
        tm = tm_ns()
        engines_dir = tm.ENGINES_DIR if tm else mgr._engines_dir
        local_dir = engines_dir / "teratts"
        if not (local_dir / "ready.marker").exists():
            raise RuntimeError(
                tr(
                    "tts.err.model_not_installed",
                    "Модель {name} не встановлена. Натисніть «Встановити» у списку локальних TTS.",
                    name="TeraTTS",
                )
            )

        self.load(local_dir)

        synth_text = format_stress_marks(adapt_text_for_local_tts(text, "ru", uk_to_ru=True), "plus")
        if not re.search(r"[А-Яа-яЁё0-9]", synth_text):
            raise RuntimeError(
                tr(
                    "tts.err.no_speakable_chars",
                    "Не вдалося озвучити текст «{text}» цією моделлю ({lang}): немає підтримуваних символів.",
                    text=text[:40],
                    lang="ru",
                )
            )
        if "+" in synth_text:
            accented = mgr._teratts_accent.process_all(
                synth_text,
                skip_regex=r"[А-Яа-яЁё]*\+[А-Яа-яЁё]+",
            )
        else:
            accented = mgr._teratts_accent.process_all(synth_text)
        len_scale = 1.1 / max(0.5, min(2.0, speed))
        audio = mgr._teratts_model(accented, lenght_scale=len_scale)
        samples = np.asarray(audio, dtype=np.float32).squeeze()
        mgr._warmed_models.add(("teratts", "teratts"))
        self.touch_used()
        return samples, 22050
