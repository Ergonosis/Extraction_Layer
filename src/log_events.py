from enum import Enum, auto


class LogEvent(Enum):
    READY_PROBE = auto()
    UPLOAD_CSV = auto()
    PIPELINE_RUN = auto()
    GET_REQUEST_ORIGIN = auto()
