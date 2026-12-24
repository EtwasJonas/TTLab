from pydantic import BaseModel
from datetime import datetime
from typing import Optional, List, Dict


class MatchBase(BaseModel):
    filename: str
    original_filename: str


class MatchResponse(MatchBase):
    id: int
    duration: Optional[float] = None
    upload_date: datetime
    status: str
    error_message: Optional[str] = None
    progress: float = 0.0
    progress_message: Optional[str] = None
    match_date: Optional[datetime] = None
    player_name: Optional[str] = None
    opponent_name: Optional[str] = None
    result: Optional[str] = None
    score: Optional[str] = None
    notes: Optional[str] = None
    table_points: Optional[str] = None
    custom_title: Optional[str] = None

    class Config:
        from_attributes = True


class MatchUpdate(BaseModel):
    match_date: Optional[datetime] = None
    player_name: Optional[str] = None
    opponent_name: Optional[str] = None
    result: Optional[str] = None
    score: Optional[str] = None
    notes: Optional[str] = None
    table_points: Optional[str] = None
    custom_title: Optional[str] = None


class RallyBase(BaseModel):
    start_time: float
    end_time: float
    duration: float


class RallyResponse(RallyBase):
    id: int
    match_id: int
    core_start: Optional[float] = None
    core_end: Optional[float] = None
    start_offset: Optional[float] = None
    end_offset: Optional[float] = None
    clip_filename: Optional[str] = None
    is_highlight: bool = False
    highlight_score: float = 0.0
    validation_status: str = "accepted"
    confidence: float = 0.0
    impact_count: int = 0
    user_marked_highlight: bool = False
    notes: Optional[str] = None
    model_version: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


class RallyDetectionResponse(BaseModel):
    match_id: int
    rallies: List[RallyResponse]
    total_rallies: int


class UploadResponse(BaseModel):
    match_id: int
    filename: str
    message: str


class ProcessingStatus(BaseModel):
    match_id: int
    status: str
    progress: Optional[float] = None
    progress_message: Optional[str] = None
    rallies_count: Optional[int] = None


class RallyUpdate(BaseModel):
    validation_status: Optional[str] = None
    user_marked_highlight: Optional[bool] = None
    notes: Optional[str] = None
    start_offset: Optional[float] = None
    end_offset: Optional[float] = None


class ClipSettingsResponse(BaseModel):
    start_offset: float
    end_offset: float


class ClipSettingsUpdate(BaseModel):
    start_offset: float
    end_offset: float


# --- V0.6: Labeling tool (ball-tracking dataset) ---


class AnnotationCreate(BaseModel):
    """One labeled frame of a match video.

    bboxes is a list of YOLO boxes [cx, cy, w, h] (normalized 0..1), one
    per visible ball - a frame with several balls on the floor gets
    several boxes. An empty list marks a negative sample (no ball).
    """
    match_id: int
    frame_index: int
    bboxes: List[List[float]] = []


class DatasetCreate(BaseModel):
    name: str


class DatasetExport(BaseModel):
    val_ratio: float = 0.2
    seed: int = 42


# --- Boundary review (offline tuning helper) ---

class BoundaryReviewRally(BaseModel):
    desired_start: float
    desired_end: float
    good: bool = False
    note: str = ""
    end_type: Optional[str] = None
    throwback_start: Optional[float] = None
    not_a_rally: bool = False


class BoundaryReviewUpdate(BaseModel):
    rallies: Dict[str, BoundaryReviewRally] = {}
