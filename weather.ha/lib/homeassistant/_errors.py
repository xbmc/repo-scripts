from dataclasses import dataclass

import requests


class RequestErrorCode:
    """Our own (negative) error codes. Positive codes are plain HTTP status codes from Home Assistant."""
    UNREACHABLE = -1            # no answer at all: wrong address, HA off, network not up yet
    NOT_HOME_ASSISTANT = -2     # something answered, but not with Home Assistant's JSON API
    SSL = -3                    # certificate could not be verified
    BAD_URL = -4                # the address can't even be used for a request
    UNEXPECTED_DATA = -5        # HA answered, but the data doesn't look like what we asked for


@dataclass
class RequestError(Exception):
    error_code: int
    url: str
    method: str
    body: str


def code_for_exception(e: Exception) -> int:
    """Which of our codes a failed request (an exception from requests) means."""
    if isinstance(e, requests.exceptions.SSLError):
        return RequestErrorCode.SSL
    if isinstance(e, (requests.exceptions.MissingSchema, requests.exceptions.InvalidSchema,
                      requests.exceptions.InvalidURL, ValueError)):
        return RequestErrorCode.BAD_URL
    return RequestErrorCode.UNREACHABLE
