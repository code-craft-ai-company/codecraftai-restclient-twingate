"""
    .. module:: aspectstwingate
        :platform: Darwin, Linux, Unix, Windows
        :synopsis: Module that contains the :class:`AspectsTwingate` class used
                   to control behaviour of Twingate GraphQL client calls.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from typing import Callable, Optional, Tuple

import logging

from requests import Session

from ccai.restclient.base.aspectsrest import (
    ActionPattern, AspectsRest, LoggingPattern,
    DEFAULT_COMPLETION_TIMEOUT, DEFAULT_COMPLETION_INTERVAL,
    DEFAULT_CONNECTION_TIMEOUT, DEFAULT_INACTIVITY_TIMEOUT,
    DEFAULT_MONITOR_DELAY, DEFAULT_RETRY_LOGGING_INTERVAL,
    DEFAULT_LOGGING_PATTERN, DEFAULT_MUST_CONNECT,
    DEFAULT_ALLOWED_ERROR_CODES, DEFAULT_ALLOWED_CONNECTION_EXCEPTIONS,
    DEFAULT_CONNECTION_EXCEPTION_FILTER,
)


DEFAULT_MUTATION_DEPENDENCY_PAUSE_SECONDS = 0.5

#: The Admin API allows 60 reads and 20 writes per minute per account and
#: answers ``429`` when a one-minute window is exhausted; the caller should
#: "retry the request after the time period specified in the response"
#: (https://www.twingate.com/docs/api-overview, Rate limits).  A 429 means the
#: request was refused before it ran, so re-sending it is safe even for a
#: mutation.  By default a call keeps retrying for about one window.
DEFAULT_RATE_LIMIT_MAX_ATTEMPTS = 8
DEFAULT_RATE_LIMIT_DEADLINE_SECONDS = 65.0
DEFAULT_RATE_LIMIT_INITIAL_BACKOFF_SECONDS = 2.0
DEFAULT_RATE_LIMIT_MAX_BACKOFF_SECONDS = 30.0

#: Twingate API keys are static: a 401 means the key is wrong, revoked or
#: expired, and re-establishing the session sends the same key again.
DEFAULT_TWINGATE_REAUTHENTICATE = False


class AspectsTwingate(AspectsRest):
    """
        :class:`AspectsTwingate` extends :class:`AspectsRest` with a
        Twingate-specific knob — ``mutation_dependency_pause_seconds`` —
        used by :meth:`TwingateClient.apply_acl` to space out dependent
        mutation phases when the Twingate API surfaces eventual
        consistency lag.

        Set ``mutation_dependency_pause_seconds=0`` for tests so the
        three-phase apply executes without wall-clock pauses.
    """

    def __init__(self, *,
                 action_pattern: ActionPattern = ActionPattern.SINGLE_CALL,
                 completion_timeout: float = DEFAULT_COMPLETION_TIMEOUT,
                 completion_interval: float = DEFAULT_COMPLETION_INTERVAL,
                 connection_timeout: float = DEFAULT_CONNECTION_TIMEOUT,
                 inactivity_timeout: float = DEFAULT_INACTIVITY_TIMEOUT,
                 monitor_delay: float = DEFAULT_MONITOR_DELAY,
                 logging_pattern: LoggingPattern = DEFAULT_LOGGING_PATTERN,
                 retry_logging_interval: int = DEFAULT_RETRY_LOGGING_INTERVAL,
                 allowed_error_codes: Tuple[int, ...] = DEFAULT_ALLOWED_ERROR_CODES,
                 allowed_connection_exceptions: Tuple[BaseException, ...] = DEFAULT_ALLOWED_CONNECTION_EXCEPTIONS,
                 must_connect: bool = DEFAULT_MUST_CONNECT,
                 logger: Optional[logging.Logger] = None,
                 session: Optional[Session] = None,
                 mutation_dependency_pause_seconds: float = DEFAULT_MUTATION_DEPENDENCY_PAUSE_SECONDS,
                 connection_exception_filter: Optional[Callable[[BaseException], bool]] = DEFAULT_CONNECTION_EXCEPTION_FILTER,
                 reauthenticate: bool = DEFAULT_TWINGATE_REAUTHENTICATE,
                 rate_limit_max_attempts: int = DEFAULT_RATE_LIMIT_MAX_ATTEMPTS,
                 rate_limit_deadline_seconds: float = DEFAULT_RATE_LIMIT_DEADLINE_SECONDS,
                 rate_limit_initial_backoff_seconds: float = DEFAULT_RATE_LIMIT_INITIAL_BACKOFF_SECONDS,
                 rate_limit_max_backoff_seconds: float = DEFAULT_RATE_LIMIT_MAX_BACKOFF_SECONDS):
        """
            Initialize a Twingate-specific aspects bundle.

            :param action_pattern: REST action pattern from the base.
            :param completion_timeout: REST completion timeout from the base.
            :param completion_interval: REST completion interval from the base.
            :param connection_timeout: REST connection timeout from the base.
            :param inactivity_timeout: REST inactivity timeout from the base.
            :param monitor_delay: REST monitor delay from the base.
            :param logging_pattern: REST logging pattern from the base.
            :param retry_logging_interval: REST retry logging interval.
            :param allowed_error_codes: REST allowed error codes from the base.
            :param allowed_connection_exceptions: REST allowed exceptions.
            :param must_connect: REST must-connect flag from the base.
            :param logger: Optional logger override.
            :param session: Optional pre-created session.
            :param mutation_dependency_pause_seconds: Pause between
                dependent mutation phases inside ``apply_acl`` to
                accommodate eventual consistency.
            :param connection_exception_filter: Passed to
                :class:`AspectsRest` (D31): which send failures count as
                connection failures a call pattern may retry. The default
                accepts only failures before the request was delivered, so a
                GraphQL mutation is never re-sent by default.
            :param reauthenticate: Passed to :class:`AspectsRest` (D31) and
                honoured by :meth:`TwingateClient.graphql_call`: whether a 401
                answer re-establishes the session and re-sends the call once.
                Off by default: a Twingate API key is static, so a 401 is
                terminal and reported with what to check.
            :param rate_limit_max_attempts: Most sends of one call while the
                API answers 429 (1 = never retry a 429).
            :param rate_limit_deadline_seconds: Longest time one call keeps
                retrying 429 answers, sleeps included.
            :param rate_limit_initial_backoff_seconds: Wait before the first
                re-send when the 429 names no wait (``Retry-After``);
                doubled on each further 429.
            :param rate_limit_max_backoff_seconds: Longest single computed
                wait.  A ``Retry-After`` the API sends is honoured as given,
                within the deadline.

            :returns: ``None``.
        """
        # The base AspectsRest freezes itself at the end of its __init__;
        # we must add our own attribute prior to that freeze. We piggyback
        # by temporarily flipping the frozen flag after super().__init__().
        super().__init__(
            action_pattern=action_pattern,
            completion_timeout=completion_timeout,
            completion_interval=completion_interval,
            connection_timeout=connection_timeout,
            inactivity_timeout=inactivity_timeout,
            monitor_delay=monitor_delay,
            logging_pattern=logging_pattern,
            retry_logging_interval=retry_logging_interval,
            allowed_error_codes=allowed_error_codes,
            allowed_connection_exceptions=allowed_connection_exceptions,
            must_connect=must_connect,
            logger=logger,
            session=session,
            connection_exception_filter=connection_exception_filter,
            reauthenticate=reauthenticate,
        )

        object.__setattr__(self, "__frozen__", False)
        self.mutation_dependency_pause_seconds = mutation_dependency_pause_seconds
        self.rate_limit_max_attempts = max(1, int(rate_limit_max_attempts))
        self.rate_limit_deadline_seconds = max(0.0, float(rate_limit_deadline_seconds))
        self.rate_limit_initial_backoff_seconds = max(0.0, float(rate_limit_initial_backoff_seconds))
        self.rate_limit_max_backoff_seconds = max(0.0, float(rate_limit_max_backoff_seconds))
        object.__setattr__(self, "__frozen__", True)
        return


DEFAULT_TWINGATE_ASPECTS = AspectsTwingate()


__all__ = [
    "AspectsTwingate",
    "DEFAULT_TWINGATE_ASPECTS",
    "DEFAULT_MUTATION_DEPENDENCY_PAUSE_SECONDS",
    "DEFAULT_RATE_LIMIT_DEADLINE_SECONDS",
    "DEFAULT_RATE_LIMIT_INITIAL_BACKOFF_SECONDS",
    "DEFAULT_RATE_LIMIT_MAX_ATTEMPTS",
    "DEFAULT_RATE_LIMIT_MAX_BACKOFF_SECONDS",
    "DEFAULT_TWINGATE_REAUTHENTICATE",
]
