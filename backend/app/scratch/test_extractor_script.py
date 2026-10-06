import re

test_cases = [
    "Add permission set 'Sales Console User' – Alex Johnson",
    "Please grant Sales Console User access to Alex Johnson",
    "Assign Alex Johnson the Sales Console User permission set",
    "Alex Johnson needs Sales Console User permission set added"
]

def extract_free_text(tc):
    # Free text user extraction
    m_user = re.search(r"(?:access to|grant access to|assigned to|given to|for|to)\s+([A-Z][a-z]+\s+[A-Z][a-z]+)", tc, re.IGNORECASE)
    if not m_user:
        m_user = re.search(r"(?:–|-)\s*([A-Z][a-z]+\s+[A-Z][a-z]+)", tc)
    if not m_user:
        m_user = re.search(r"(?:grant|assign)\s+([A-Z][a-z]+\s+[A-Z][a-z]+)\s+(?:the|a|permission|set|access)", tc, re.IGNORECASE)
    if not m_user:
        m_user = re.search(r"^([A-Z][a-z]+\s+[A-Z][a-z]+)\s+(?:needs|requires)", tc, re.IGNORECASE)

    user_name = m_user.group(1).strip() if m_user else None

    # Free text permission set extraction
    m_ps = re.search(r"grant\s+([A-Za-z0-9\-_ ]+?)\s+access", tc, re.IGNORECASE)
    if not m_ps:
        m_ps = re.search(r"the\s+([A-Za-z0-9\-_ ]+?)\s+permission set", tc, re.IGNORECASE)
    if not m_ps:
        m_ps = re.search(r"needs\s+([A-Za-z0-9\-_ ]+?)\s+permission set", tc, re.IGNORECASE)
    if not m_ps:
        m_ps = re.search(r"permission set\s*['\"]?([A-Za-z0-9\-_ ]+?)['\"]?\s*(?:–|-|\n|$)", tc, re.IGNORECASE)

    ps_name = m_ps.group(1).strip("'\" ") if m_ps else None
    return user_name, ps_name

for tc in test_cases:
    u, p = extract_free_text(tc)
    print("INPUT:", tc)
    print("USER:", u, "| PERM:", p)
    print("-" * 40)
