"""
SortIt - File Classifier
Determines the category of a file using filename rules, dynamic extensions
(including compound extensions like .tar.gz), and MIME type fallback.
"""

from __future__ import annotations

import fnmatch
import mimetypes
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from config.config_loader import FilenameRule
from utils.logger import get_logger

logger = get_logger("classifier")

# Ensure the mimetypes database is loaded
mimetypes.init()


class FileClassifier:
    """
    Classifies a file into one of the configured categories.
    Falls back to 'others' if no match is found.
    """

    def __init__(
        self,
        categories: Dict[str, List[str]],
        filename_rules: Optional[List[FilenameRule]] = None,
    ):
        self._extension_map: Dict[str, str] = {}
        self._filename_rules: List[Tuple[FilenameRule, Optional[re.Pattern]]] = []
        self._build_extension_map(categories)
        self._compile_filename_rules(filename_rules or [])

    def _build_extension_map(self, categories: Dict[str, List[str]]) -> None:
        """Build a flat extension → category lookup table from dynamic categories."""
        for category, extensions in categories.items():
            cat_clean = str(category).strip()
            if not cat_clean:
                continue
            for ext in extensions:
                cleaned = str(ext).strip().lower()
                if not cleaned:
                    continue
                if not cleaned.startswith("."):
                    cleaned = f".{cleaned}"
                self._extension_map[cleaned] = cat_clean

    def _compile_filename_rules(self, rules: List[FilenameRule]) -> None:
        """Pre-compile regex rules while leaving glob rules as-is."""
        for rule in rules:
            compiled: Optional[re.Pattern] = None
            if rule.pattern.startswith("regex:"):
                expr = rule.pattern[len("regex:"):]
                flags = 0 if rule.case_sensitive else re.IGNORECASE
                try:
                    compiled = re.compile(expr, flags)
                except re.error as exc:
                    logger.warning(f"Invalid regex rule '{rule.name}' ({expr}): {exc}")
                    continue
            self._filename_rules.append((rule, compiled))

    def classify(self, file_path: str) -> str:
        """
        Return the category string for the given file path.
        Detection order:
          1. Filename rules (glob / regex)
          2. Compound extension lookup (e.g. .tar.gz)
          3. Single extension lookup (fast path)
          4. MIME type fallback
          5. 'others' default
        """
        path = Path(file_path)
        name = path.name

        # 1. Filename rules
        for rule, compiled in self._filename_rules:
            if compiled is not None:
                if compiled.search(name):
                    logger.debug(f"Classified '{name}' as '{rule.category}' via regex rule '{rule.name}'.")
                    return rule.category
            else:
                target_name = name if rule.case_sensitive else name.lower()
                target_pattern = rule.pattern if rule.case_sensitive else rule.pattern.lower()
                if fnmatch.fnmatch(target_name, target_pattern):
                    logger.debug(f"Classified '{name}' as '{rule.category}' via glob rule '{rule.name}'.")
                    return rule.category

        # 2. Compound extension match (e.g., .tar.gz, .tar.bz2)
        suffixes = [s.lower() for s in path.suffixes]
        if len(suffixes) >= 2:
            compound = "".join(suffixes[-2:])
            if compound in self._extension_map:
                category = self._extension_map[compound]
                logger.debug(f"Classified '{name}' as '{category}' via compound extension '{compound}'.")
                return category

        # 3. Single extension match
        suffix = path.suffix.lower()
        if suffix in self._extension_map:
            category = self._extension_map[suffix]
            logger.debug(f"Classified '{name}' as '{category}' via extension '{suffix}'.")
            return category

        # 4. MIME type fallback
        mime_type, _ = mimetypes.guess_type(str(path))
        if mime_type:
            category = self._mime_to_category(mime_type)
            if category != "others":
                logger.debug(f"Classified '{name}' as '{category}' via MIME '{mime_type}'.")
                return category

        logger.debug(f"Could not classify '{name}', defaulting to 'others'.")
        return "others"

    @staticmethod
    def _mime_to_category(mime_type: str) -> str:
        """Coarse MIME prefix → category mapping."""
        prefix = mime_type.split("/")[0]
        mime_map = {
            "image": "images",
            "video": "videos",
            "audio": "audio",
            "text":  "documents",
        }
        return mime_map.get(prefix, "others")
