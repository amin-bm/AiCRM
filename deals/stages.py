from .models import Deal

# Stage colors used across the UI (kanban columns, dashboard pipeline, badges).
STAGE_COLORS = {
    Deal.Stage.LEAD: '#38bdf8',
    Deal.Stage.CONTACTED: '#818cf8',
    Deal.Stage.PROPOSAL: '#fbbf24',
    Deal.Stage.NEGOTIATION: '#f472b6',
    Deal.Stage.WON: '#34d399',
    Deal.Stage.LOST: '#f87171',
}

OPEN_STAGES = [
    Deal.Stage.LEAD,
    Deal.Stage.CONTACTED,
    Deal.Stage.PROPOSAL,
    Deal.Stage.NEGOTIATION,
]
