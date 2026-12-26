"""EduBridge content ingestion.

Generic, runtime, on-device parser: turns ANY downloaded Kolibri content
(any unit / lesson / single exercise, any Perseus widget type) into an
AI-readable problem record. Decoupled from how the download is triggered.

Public entry point: ingest.importer.import_node()
"""
