from pydantic import BaseModel, Field
from typing import List

class ErrorItem(BaseModel):
    id: int
    start: int = Field(..., description="Абсолютный начальный символ (char offset) в исходном тексте")
    end: int = Field(..., description="Абсолютный конечный символ (char offset)")
    error_text: str = Field(..., description="Исходный фрагмент с ошибкой")
    suggested_text: str = Field(..., description="Предлагаемый правильный вариант")
    type: str = Field(..., description="Категория: 'reference_toponym' | 'reference_fio' | 'reference_org' | 'punctuation' | 'grammar' | 'spelling' | 'oov'")
    severity: str = Field(default="critical", description="'critical' | 'warning' | 'info'")
    rule: str = Field(..., description="Название правила / источника проверки")
    explanation: str = Field(..., description="Понятное человеку объяснение ошибки")

class DocumentCheckResponse(BaseModel):
    document_id: str
    filename: str
    processing_time_ms: int
    stats: dict
    errors: List[ErrorItem]
    warnings: List[str] = Field(default_factory=list, description="Предупреждения (например, об отсутствии токена GigaChat)")
