"""Pydantic models for API request/response validation."""

from pydantic import AliasChoices, BaseModel, ConfigDict, Field


class ChatRequest(BaseModel):
    """Request model for the chat endpoint."""

    model_config = ConfigDict(populate_by_name=True)

    message: str = Field(..., min_length=1, description="User message")
    session_id: str = Field(default="default", min_length=1, description="Conversation session ID")
    MI_Id: int | None = Field(
        default=None,
        validation_alias=AliasChoices("MI_Id", "mi_id"),
        description="Optional VMS Institution ID",
    )
    User_Id: int | None = Field(
        default=None,
        validation_alias=AliasChoices("User_Id", "user_id"),
        description="Optional VMS User ID",
    )


class ChatResponse(BaseModel):
    """Response model for the chat endpoint."""

    session_id: str = Field(..., description="Conversation session ID")
    answer: str = Field(..., description="AI response")

