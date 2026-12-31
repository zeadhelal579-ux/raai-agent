# Validates local API input and versioned task and review requests.
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class RequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SessionRequest(RequestBody):
    launch_secret: str = Field(min_length=1, max_length=160)


class FolderRequest(RequestBody):
    parent_id: str
    name: str = Field(min_length=1, max_length=200)


class ScanRequest(RequestBody):
    folder_id: str | None = None


class ChatRequest(RequestBody):
    title: str = Field(default="New chat", min_length=1, max_length=150)


class ChatPatch(RequestBody):
    title: str | None = Field(default=None, min_length=1, max_length=150)
    archived: bool | None = None


class Requirement(RequestBody):
    requirement_id: str = Field(min_length=1, max_length=60)
    label: str = Field(min_length=1, max_length=700)
    required: bool = True
    locator: str | None = None


class Scope(RequestBody):
    folder_id: str | None = None
    document_id: str | None = None
    historical: bool = False
    as_of_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")

    @field_validator("as_of_date")
    @classmethod
    def check_calendar_date(cls, value: str | None) -> str | None:
        if value is not None:
            date.fromisoformat(value)
        return value


class TaskRequest(RequestBody):
    message: str = Field(min_length=1, max_length=6000)
    attachment_ids: list[str] = Field(default_factory=list, max_length=12)
    scope: Scope = Field(default_factory=Scope)
    snapshot_id: str | None = None
    output_language: Literal["en", "ar"] = "en"
    review_requirements: bool = False
    requirements: list[Requirement] = Field(default_factory=list, max_length=24)
    word_limit: int | None = Field(default=None, ge=1, le=5000)

    @model_validator(mode="after")
    def unique_requirements(self):
        if len({item.requirement_id for item in self.requirements}) != len(self.requirements):
            raise ValueError("Requirements need unique IDs.")
        return self


class RequirementsPatch(RequestBody):
    expected_row_version: int = Field(ge=1)
    requirements: list[Requirement] = Field(min_length=1, max_length=24)
    word_limit: int | None = Field(default=None, ge=1, le=5000)


class ChangeRequest(RequestBody):
    operation: Literal[
        "rename", "move", "archive", "restore", "supersede", "edit_fact", "undo", "distribution"
    ]
    values: dict = Field(default_factory=dict)


class DecisionRequest(RequestBody):
    decision: Literal["approve", "edit", "reject", "defer"]
    expected_row_version: int = Field(ge=1)
    edit: dict | None = None


class ApplyRequest(RequestBody):
    selected_ids: list[str] = Field(min_length=1, max_length=300)
    expected_snapshot_id: str
    plan_version: int = Field(ge=1)


class ApproveSelection(RequestBody):
    expected_snapshot_id: str
    plan_version: int = Field(ge=1)
    item_versions: dict[str, int] = Field(min_length=1, max_length=300)


class EditResult(RequestBody):
    expected_result_revision: str
    markdown: str = Field(min_length=1, max_length=60000)


class FinalizeResult(RequestBody):
    expected_result_revision: str
    acknowledge_paraphrases: bool = False


class ExportRequest(RequestBody):
    result_revision_id: str
    format: Literal["md", "txt"] = "md"
    with_sources: bool = True
    draft: bool = False


class ImportEntry(RequestBody):
    folder_id: str | None = None
    relative_name: str | None = Field(default=None, max_length=500)
    document_id: str | None = None
    source_published_at: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    retain_missing_sections: bool = False

    @field_validator("source_published_at")
    @classmethod
    def check_calendar_date(cls, value: str | None) -> str | None:
        if value is not None:
            date.fromisoformat(value)
        return value


class ImportManifest(RequestBody):
    files: list[ImportEntry] = Field(default_factory=list, max_length=300)
    scan_item_ids: list[str] = Field(default_factory=list, max_length=300)


class MaintenanceRequest(RequestBody):
    document_revision_id: str | None = None
    category: str | None = Field(default=None, pattern=r"^[\w-]{1,80}$")
    snapshot_id: str | None = None


class CalculationRequest(RequestBody):
    operation: Literal["sum", "count_distinct", "ratio"]
    evidence_ids: list[str] = Field(min_length=1, max_length=1000)
    record_field: str | None = Field(default=None, max_length=200)
    snapshot_id: str | None = None
    unit: str = Field(min_length=1, max_length=80)
    scope: str = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def distinct_sources(self):
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise ValueError("Select each evidence item only once.")
        if self.operation == "ratio" and len(self.evidence_ids) != 2:
            raise ValueError("Ratio requires exactly two ordered evidence items.")
        return self
