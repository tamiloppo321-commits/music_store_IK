from typing import Annotated
from langchain_core.messages import SystemMessage
from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState
from sqlalchemy import text
from db import ENGINE


def _extract_verified_customer_id(messages: list) -> int | None:
    """Reads verified customer_id injected via SystemMessage."""
    for msg in messages:
        if isinstance(msg, SystemMessage) and "VERIFIED_CUSTOMER_ID:" in str(msg.content):
            try:
                return int(str(msg.content).split("VERIFIED_CUSTOMER_ID:")[1].split()[0])
            except (IndexError, ValueError):
                return None
    return None


# ==========================================
# MUSIC CATALOG AGENT TOOLS (5 Tools)
# ==========================================

@tool
def get_albums_by_artist(artist_name: str) -> list[dict]:
    """Find albums by a given artist name."""
    query = text("""
        SELECT al.AlbumId, al.Title AS AlbumTitle, ar.Name AS ArtistName
        FROM Album al
        JOIN Artist ar ON al.ArtistId = ar.ArtistId
        WHERE LOWER(ar.Name) LIKE LOWER(:artist)
        ORDER BY al.Title
        LIMIT 25
    """)
    with ENGINE.connect() as conn:
        rows = conn.execute(query, {"artist": f"%{artist_name}%"}).mappings().all()
        return [dict(r) for r in rows]


@tool
def get_tracks_by_artist(artist_name: str) -> list[dict]:
    """Find tracks by a given artist name."""
    query = text("""
        SELECT t.TrackId, t.Name AS TrackName, al.Title AS AlbumTitle, t.UnitPrice
        FROM Track t
        JOIN Album al ON t.AlbumId = al.AlbumId
        JOIN Artist ar ON al.ArtistId = ar.ArtistId
        WHERE LOWER(ar.Name) LIKE LOWER(:artist)
        ORDER BY al.Title, t.Name
        LIMIT 25
    """)
    with ENGINE.connect() as conn:
        rows = conn.execute(query, {"artist": f"%{artist_name}%"}).mappings().all()
        return [dict(r) for r in rows]


@tool
def get_songs_by_genre(genre_name: str) -> list[dict]:
    """Find songs in a genre with artist diversity (max 2 tracks per artist)."""
    query = text("""
        WITH RankedTracks AS (
            SELECT
                t.TrackId,
                t.Name AS TrackName,
                ar.Name AS ArtistName,
                g.Name AS Genre,
                t.UnitPrice,
                ROW_NUMBER() OVER (PARTITION BY ar.ArtistId ORDER BY t.Name) AS rn
            FROM Track t
            JOIN Genre g ON t.GenreId = g.GenreId
            JOIN Album al ON t.AlbumId = al.AlbumId
            JOIN Artist ar ON al.ArtistId = ar.ArtistId
            WHERE LOWER(g.Name) LIKE LOWER(:genre)
        )
        SELECT TrackId, TrackName, ArtistName, Genre, UnitPrice
        FROM RankedTracks
        WHERE rn <= 2
        LIMIT 20
    """)
    with ENGINE.connect() as conn:
        rows = conn.execute(query, {"genre": f"%{genre_name}%"}).mappings().all()
        return [dict(r) for r in rows]


@tool
def search_songs_by_title(title_query: str) -> list[dict]:
    """Search for songs by track title."""
    query = text("""
        SELECT t.TrackId, t.Name AS TrackName, ar.Name AS ArtistName, al.Title AS AlbumTitle, t.UnitPrice
        FROM Track t
        JOIN Album al ON t.AlbumId = al.AlbumId
        JOIN Artist ar ON al.ArtistId = ar.ArtistId
        WHERE LOWER(t.Name) LIKE LOWER(:title)
        ORDER BY t.Name
        LIMIT 20
    """)
    with ENGINE.connect() as conn:
        rows = conn.execute(query, {"title": f"%{title_query}%"}).mappings().all()
        return [dict(r) for r in rows]


@tool
def get_track_details_by_id(track_id: int) -> dict:
    """Get full details (composer, duration, bytes, price) for a specific TrackId."""
    query = text("""
        SELECT t.TrackId, t.Name AS TrackName, ar.Name AS ArtistName, al.Title AS AlbumTitle,
               g.Name AS Genre, t.Composer, t.Milliseconds, t.UnitPrice
        FROM Track t
        LEFT JOIN Album al ON t.AlbumId = al.AlbumId
        LEFT JOIN Artist ar ON al.ArtistId = ar.ArtistId
        LEFT JOIN Genre g ON t.GenreId = g.GenreId
        WHERE t.TrackId = :tid
    """)
    with ENGINE.connect() as conn:
        row = conn.execute(query, {"tid": track_id}).mappings().first()
        return dict(row) if row else {"error": f"No track found with ID {track_id}"}


MUSIC_TOOLS = [
    get_albums_by_artist,
    get_tracks_by_artist,
    get_songs_by_genre,
    search_songs_by_title,
    get_track_details_by_id,
]


# ==========================================
# INVOICE AGENT TOOLS (4 Tools - Auth Scoped)
# ==========================================

@tool
def get_customer_invoices(state: Annotated[dict, InjectedState]) -> list[dict]:
    """Get all invoices for the verified customer sorted by most recent date."""
    cid = _extract_verified_customer_id(state.get("messages", []))
    if not cid:
        return [{"error": "Customer identity not verified."}]

    query = text("""
        SELECT InvoiceId, InvoiceDate, BillingAddress, BillingCity, BillingCountry, Total
        FROM Invoice
        WHERE CustomerId = :cid
        ORDER BY InvoiceDate DESC
    """)
    with ENGINE.connect() as conn:
        rows = conn.execute(query, {"cid": cid}).mappings().all()
        return [dict(r) for r in rows]


@tool
def get_purchased_tracks(state: Annotated[dict, InjectedState]) -> list[dict]:
    """Get all tracks purchased by the verified customer sorted by price descending."""
    cid = _extract_verified_customer_id(state.get("messages", []))
    if not cid:
        return [{"error": "Customer identity not verified."}]

    query = text("""
        SELECT t.TrackId, t.Name AS TrackName, ar.Name AS ArtistName, il.UnitPrice, il.Quantity, i.InvoiceDate
        FROM InvoiceLine il
        JOIN Invoice i ON il.InvoiceId = i.InvoiceId
        JOIN Track t ON il.TrackId = t.TrackId
        JOIN Album al ON t.AlbumId = al.AlbumId
        JOIN Artist ar ON al.ArtistId = ar.ArtistId
        WHERE i.CustomerId = :cid
        ORDER BY il.UnitPrice DESC, t.Name ASC
    """)
    with ENGINE.connect() as conn:
        rows = conn.execute(query, {"cid": cid}).mappings().all()
        return [dict(r) for r in rows]


@tool
def get_support_rep_info(state: Annotated[dict, InjectedState]) -> dict:
    """Look up the assigned support representative for the verified customer."""
    cid = _extract_verified_customer_id(state.get("messages", []))
    if not cid:
        return {"error": "Customer identity not verified."}

    query = text("""
        SELECT e.FirstName, e.LastName, e.Title, e.Email, e.Phone
        FROM Customer c
        JOIN Employee e ON c.SupportRepId = e.EmployeeId
        WHERE c.CustomerId = :cid
    """)
    with ENGINE.connect() as conn:
        row = conn.execute(query, {"cid": cid}).mappings().first()
        return dict(row) if row else {"error": "No support representative assigned."}


@tool
def get_invoice_line_items(invoice_id: int, state: Annotated[dict, InjectedState]) -> list[dict]:
    """Get itemized tracks and prices for a specific InvoiceId belonging to the verified customer."""
    cid = _extract_verified_customer_id(state.get("messages", []))
    if not cid:
        return [{"error": "Customer identity not verified."}]

    query = text("""
        SELECT il.InvoiceLineId, t.Name AS TrackName, ar.Name AS ArtistName, il.UnitPrice, il.Quantity
        FROM InvoiceLine il
        JOIN Invoice i ON il.InvoiceId = i.InvoiceId
        JOIN Track t ON il.TrackId = t.TrackId
        JOIN Album al ON t.AlbumId = al.AlbumId
        JOIN Artist ar ON al.ArtistId = ar.ArtistId
        WHERE i.InvoiceId = :inv_id AND i.CustomerId = :cid
    """)
    with ENGINE.connect() as conn:
        rows = conn.execute(query, {"inv_id": invoice_id, "cid": cid}).mappings().all()
        return [dict(r) for r in rows] if rows else [{"error": "Invoice not found for your account."}]


INVOICE_TOOLS = [
    get_customer_invoices,
    get_purchased_tracks,
    get_support_rep_info,
    get_invoice_line_items,
]
