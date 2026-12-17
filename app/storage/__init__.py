"""Native multi-cloud storage layer for CloudPilot (inspired by OpenList, zero external OpenList dependency)."""
from .base import BaseDriver, CapacityInfo, DriverSpec, FieldOption, FieldSpec, FileItem, normalize_rel_path
from .manager import STORAGES, StorageManager, normalize_media_dir, normalize_mount_path, public_mount
from .registry import (
    DRIVER_CLASSES,
    DRIVER_SPECS,
    DRIVER_SPEC_MAP,
    get_driver_spec,
    instantiate_driver,
    mask_addition,
    merge_addition,
)

__all__ = [
    "BaseDriver",
    "CapacityInfo",
    "DRIVER_CLASSES",
    "DRIVER_SPECS",
    "DRIVER_SPEC_MAP",
    "DriverSpec",
    "FieldOption",
    "FieldSpec",
    "FileItem",
    "STORAGES",
    "StorageManager",
    "get_driver_spec",
    "instantiate_driver",
    "mask_addition",
    "merge_addition",
    "normalize_media_dir",
    "normalize_mount_path",
    "normalize_rel_path",
    "public_mount",
]
