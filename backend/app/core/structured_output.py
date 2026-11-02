import logging
from typing import Type, TypeVar, Optional, Tuple, Dict, Any, Callable
from pydantic import BaseModel, ValidationError

logger = logging.getLogger("structured_output")
logger.setLevel(logging.INFO)

M = TypeVar("M", bound=BaseModel)


def validate_structured_output(
    payload: Dict[str, Any],
    model_cls: Type[M]
) -> Tuple[Optional[M], Optional[str]]:
    """
    Validates a raw dictionary against a Pydantic schema model.
    Returns (validated_model, None) on success, or (None, error_message) on failure.
    """
    if not isinstance(payload, dict):
        return None, f"Expected dictionary payload, got {type(payload).__name__}"

    try:
        instance = model_cls.model_validate(payload)
        return instance, None
    except ValidationError as e:
        error_details = str(e)
        logger.warning(f"[StructuredOutput] Validation failed for {model_cls.__name__}: {error_details}")
        return None, error_details


async def parse_and_validate_with_retry(
    raw_data: Dict[str, Any],
    model_cls: Type[M],
    retry_generator: Optional[Callable[[], Any]] = None
) -> Tuple[Optional[M], str]:
    """
    Validates structured agent output against Pydantic model.
    If validation fails and retry_generator is provided, retries once.
    On final failure, returns (None, 'Needs Human') indicator.
    """
    result, err = validate_structured_output(raw_data, model_cls)
    if result is not None:
        return result, "VALIDATED"

    if retry_generator:
        logger.info(f"[StructuredOutput] Attempting single retry for {model_cls.__name__}...")
        try:
            retry_data = await retry_generator() if callable(retry_generator) else None
            if isinstance(retry_data, dict):
                result2, err2 = validate_structured_output(retry_data, model_cls)
                if result2 is not None:
                    return result2, "VALIDATED_ON_RETRY"
        except Exception as retry_ex:
            logger.warning(f"[StructuredOutput] Retry invocation failed: {retry_ex}")

    logger.error(f"[StructuredOutput] Schema validation permanently failed for {model_cls.__name__}. Routing to Needs Human.")
    return None, "NEEDS_HUMAN"
