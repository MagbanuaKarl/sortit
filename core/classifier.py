"""
SortIt - File Classifier
Determines the category of a file using its extension and MIME type.
"""

import mimetypes
from pathlib import Path
from typing import Dict, List

from config.config_loader import CategoryConfig
from utils.logger import get_logger

logger = get_logger("classifier")

# Ensure the mimetypes database is loaded
mimetypes.init()


class FileClassifier:
    """
    Classifies a file into one of the configured categories.
    Falls back to 'others' if no match is found.
    """

    def __init__(self, category_config: CategoryConfig):
        self._extension_map: Dict[str, str] = {}
        self._build_extension_map(category_config)

    def _build_extension_map(self, config: CategoryConfig) -> None:
        """Build a flat extension → category lookup table."""
        mapping = {
            "documents": config.documents,
            "images":    config.images,
            "videos":    config.videos,
            "audio":     config.audio,
            "archives":  config.archives,
            "code":      config.code,
        }
        for category, extensions in mapping.items():
            for ext in extensions:
                self._extension_map[ext.lower()] = category

    def classify(self, file_path: str) -> str:
        """
        Return the category string for the given file path.
        Detection order:
          1. Extension lookup (fast path)
          2. MIME type fallback
          3. 'others' default
        """
        path = Path(file_path)
        suffix = path.suffix.lower()

        # 1. Extension match
        if suffix in self._extension_map:
            category = self._extension_map[suffix]
            logger.debug(f"Classified '{path.name}' as '{category}' via extension.")
            return category

        # 2. MIME type fallback
        mime_type, _ = mimetypes.guess_type(str(path))
        if mime_type:
            category = self._mime_to_category(mime_type)
            if category != "others":
                logger.debug(f"Classified '{path.name}' as '{category}' via MIME '{mime_type}'.")
                return category

        logger.debug(f"Could not classify '{path.name}', defaulting to 'others'.")
        return "others"

    @staticmethod
    def _mime_to_category(mime_type: str) -> str:
        """Coarse MIME prefix → category mapping."""
        prefix = mime_type.split("/")[0]
        mime_map = {
            "image":  "images",
            "video":  "videos",
            "audio":  "audio",
            "text":   "documents",
        }
        return mime_map.get(prefix, "others")
