"""모델이 제시한 공시 수치의 형식. 값과 인용이 원본과 일치하는지는 별도로 검증한다."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class _FilingModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False, hide_input_in_errors=True)


# runtime.memory.source_id가 생성하는 쪽수와 원문 식별자 형식만 확인한다.
SourceId = Annotated[str, Field(pattern=r"^p[1-9][0-9]*-[0-9a-f]{12}$")]


class _CitedValue(_FilingModel):
    source_ids: list[SourceId] = Field(min_length=1)


class CompetitionRatio(_CitedValue):
    value: float = Field(ge=0)
    unit: Literal["대 1"]


class CommitmentRatio(_CitedValue):
    value: float = Field(ge=0, le=100)
    unit: Literal["%"]


class OfferPrice(_CitedValue):
    value: int = Field(gt=0)
    unit: Literal["원/주"]


class FilingAnalysis(_FilingModel):
    """한 공시에서 제시한 항목별 수치와 근거. 수치를 제시하지 않은 항목은 null로 표시한다."""

    company: str = Field(pattern=r"\S")
    receipt_no: str = Field(pattern=r"^[0-9]{14}$")
    competition_ratio: CompetitionRatio | None
    commitment_ratio: CommitmentRatio | None
    offer_price: OfferPrice | None
