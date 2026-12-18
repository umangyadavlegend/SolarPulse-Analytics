"""Format-specific extractors. Each returns rows/text plus warnings.

Extractors never raise for ordinary bad input where they can instead
return a clear error message; the pipeline turns that into a report.
Optional libraries are imported lazily so the core stays runnable.
"""
