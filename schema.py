PROPOSALS_MEDIA_TYPE = "application/vnd.ga5.invoice-action-proposals+json"
RECEIPTS_MEDIA_TYPE = "application/vnd.ga5.invoice-action-receipts+json"
BATCH_MEDIA_TYPE = "application/vnd.ga5.invoice-claim-batch+json"
RESULTS_MEDIA_TYPE = "application/vnd.ga5.invoice-action-results+json"


def build_agent_card(base_url: str) -> dict:
    return {
        "name": "Invoice Action Agent",
        "description": (
            "Reads invoice claim batches, chooses exactly one business action per package "
            "(settle, request approval, hold, reject as duplicate, or open an exception), "
            "proposes those actions with cited evidence, and executes only the actions the "
            "grader/operator accepts, recording a receipt for each."
        ),
        "version": "1.0.0",
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
            "stateTransitionHistory": True,
        },
        "skills": [
            {
                "id": "invoice_action_agent",
                "name": "invoice_action_agent",
                "description": (
                    "Analyzes invoice claim packages (invoices, purchase orders, correspondence, "
                    "prior payment records) and proposes one typed action per package with "
                    "decisive evidence references and a rationale, then executes accepted "
                    "proposals and records receipts."
                ),
                "tags": ["invoice", "finance", "accounts-payable", "approval-workflow", "agentic-commerce"],
            }
        ],
        "supportedInterfaces": [
            {
                "url": base_url,
                "protocolBinding": "HTTP+JSON",
                "protocolVersion": "1.0",
            }
        ],
        "defaultInputModes": [BATCH_MEDIA_TYPE, RESULTS_MEDIA_TYPE],
        "defaultOutputModes": [PROPOSALS_MEDIA_TYPE, RECEIPTS_MEDIA_TYPE],
    }
