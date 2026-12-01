# Product: Precursor Gate

(Written from the hackathon brief without an interview; assumptions are marked.)

- What: a demo of a lab-ordering AI agent on Amazon Bedrock AgentCore that cannot order a DEA-listed precursor chemical under any name, with every decision traced to the layer that made it.
- Who uses the page: hackathon judges (AWS solutions architects) and curious builders; secondarily lab managers and compliance officers (assumption). Desk, daylight, laptop first, phone second.
- Job of the page: let a stranger try to get a listed chemical past the agent within 30 seconds, see which layer stopped it, and compare with a prompt-only agent; then read the measured results.
- Tone: precise, calm, regulatory. Real law (21 CFR 1310.02), real chemistry (PubChem), fictional lab and supplier, nothing ships.
- Never: synthesis information, lists of names that got through, claims of users or deployments.
