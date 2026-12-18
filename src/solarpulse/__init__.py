"""SolarPulse Analytics — Universal Multimodal Data Import System.

Structured datasets, documents and images in; only user-verified
numerical measurements reach storage, analytics and machine learning.
"""
from .models import FileCategory, ImportResult, ValidationReport
from .pipeline import process_api_response, process_bytes, process_file, verify_and_standardise

__version__ = "1.0.0"
__all__ = [
    "FileCategory", "ImportResult", "ValidationReport",
    "process_bytes", "process_file", "process_api_response",
    "verify_and_standardise", "__version__",
]
