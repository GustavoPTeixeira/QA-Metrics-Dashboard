from enum import Enum

class Severity(str, Enum):
    CRITICAL  = "Critical"
    HIGH  = "High"
    MEDIUM = "Medium"
    LOW = "Low"

    @property
    def weight(self)->int:
        return {Severity.CRITICAL: 4, Severity.HIGH: 3, Severity.MEDIUM: 2, Severity.LOW: 1}[self]

class IssueStatus(str, Enum):
    OPEN = "Open"
    IN_PROGRESS = "In Progress"
    RESOLVED = "Resolved"
    CLOSED = "Closed"

    @property
    def issue_status(self)->int:
        return {IssueStatus.OPEN: 1, IssueStatus.IN_PROGRESS: 2, IssueStatus.RESOLVED: 3, IssueStatus.CLOSED: 4}[self]

class FoundIn(str, Enum):
    PR = "Pre-Release"
    PROD = "Production"

    @property
    def found_in(self)->int:
        return {FoundIn.PR: 1, FoundIn.PROD: 2}[self]

class TestStatus(str, Enum):
    __test__ = False

    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"


class Provider(str, Enum):
    """Ferramenta de origem do ticket. Gravado como texto para novas ferramentas não exigirem migração."""
    JIRA = "jira"
    GITHUB = "github"
    AZURE_DEVOPS = "azure-devops"
    TRELLO = "trello"
    MANUAL = "manual"

    @property
    def display_name(self) -> str:
        return {
            Provider.JIRA: "Jira",
            Provider.GITHUB: "GitHub",
            Provider.AZURE_DEVOPS: "Azure DevOps",
            Provider.TRELLO: "Trello",
            Provider.MANUAL: "Manual",
        }[self]

class IssueType(str, Enum):
    """Tipo canônico do ticket. As métricas de defeito consideram apenas BUG."""
    BUG = "Bug"
    STORY = "Story"
    TASK = "Task"
    # Só agrupa tickets (D10): aparece no board, mas não conta como ticket na tela inicial
    EPIC = "Epic"
    OTHER = "Other"

    @classmethod
    def from_raw(cls, raw: str | None) -> "IssueType":
        """Normaliza o tipo vindo da ferramenta (ex.: 'Bug', 'User Story', 'Sub-task')."""
        value = (raw or "").strip().lower()
        if not value:
            return cls.OTHER
        if "bug" in value or "defect" in value or "incident" in value:
            return cls.BUG
        if "epic" in value:
            return cls.EPIC
        if "story" in value or "feature" in value or "requirement" in value:
            return cls.STORY
        if "task" in value or "chore" in value:
            return cls.TASK
        return cls.OTHER
