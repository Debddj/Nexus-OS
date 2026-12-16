"""Nexus OS — Media ingestion and asset handling package."""

from dataclasses import dataclass


@dataclass
class MediaAsset:
    asset_id: str
    mime_type: str
    storage_path: str
