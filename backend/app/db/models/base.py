from datetime import datetime

from sqlmodel import Field, SQLModel


class DBBaseModel(SQLModel):
    id: int | None = Field(default=None, primary_key=True)
    create_time: datetime | None = Field(default_factory=datetime.now)
    edit_time: datetime | None = Field(default_factory=datetime.now)
