from enum import Enum


class LogEvent(Enum):
    UPLOAD_CSV = 'upload_csv'
    PIPELINE_RUN = 'pipeline_run'
