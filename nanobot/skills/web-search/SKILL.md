# DuckDuckGo Search Skill

## Description
Perform web searches using DuckDuckGo (via `ddgs` library). This skill provides search results including titles, URLs, and snippets without requiring an API key.

## Dependencies
- python3
- ddgs (`pip install ddgs`)

## Tools

### search
Search the web for a query.

**Parameters:**
- `query` (string, required): The search query.
- `max_results` (integer, optional): Maximum number of results to return (default: 5).

**Usage:**
```python
from ddgs import DDGS

def search(query, max_results=5):
    """
    Search the web using DuckDuckGo.
    """
    try:
        results = []
        with DDGS() as ddgs:
            # text() returns an iterator
            for r in ddgs.text(query, max_results=max_results):
                results.append(r)
        
        # Format the output nicely
        output = []
        for i, res in enumerate(results):
            title = res.get('title', 'No Title')
            href = res.get('href', '#')
            body = res.get('body', '')
            output.append(f"### {i+1}. [{title}]({href})
{body}
")
            
        if not output:
            return "No results found."
            
        return "
".join(output)
        
    except Exception as e:
        return f"Error performing search: {str(e)}"
```
