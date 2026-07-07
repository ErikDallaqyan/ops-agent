class ItsmError(Exception):
    pass


class ConfigError(ItsmError):
    pass


class LlmError(ItsmError):
    pass


class ToolExecutionError(ItsmError):
    pass


class CommandBlockedError(ToolExecutionError):
    pass
