import json
import uuid
from datetime import datetime
from typing import Dict, List, Optional


class CommunityForum:
    def __init__(self):
        self.posts = []
        self.users = {}
        self.categories = {
            'career_advice': 'Career Development & Advice',
            'skill_development': 'Skill Development & Learning',
            'job_search': 'Job Search & Applications',
            'interview_prep': 'Interview Preparation',
            'workplace': 'Workplace & Professional Life',
            'technology': 'Technology & Industry Trends',
            'mentorship': 'Mentorship & Networking',
            'general': 'General Discussion'
        }

    def _serialize_tags(self, raw_tags):
        if isinstance(raw_tags, list):
            return raw_tags
        if not raw_tags:
            return []
        try:
            parsed = json.loads(raw_tags)
            return parsed if isinstance(parsed, list) else []
        except (TypeError, json.JSONDecodeError):
            return []

    def _iso(self, value):
        if hasattr(value, 'isoformat'):
            return value.isoformat()
        return str(value) if value is not None else datetime.now().isoformat()

    def _fetch_replies_map(self, cursor, post_ids: List[str]) -> Dict[str, List[Dict]]:
        if not post_ids:
            return {}
        placeholders = ', '.join(['%s'] * len(post_ids))
        cursor.execute(
            f"""
            SELECT r.id, r.post_id, r.user_id, r.content, r.likes, r.created_at,
                   u.name AS author_name
            FROM forum_replies r
            LEFT JOIN users u ON u.id = r.user_id
            WHERE r.post_id IN ({placeholders})
            ORDER BY r.created_at ASC
            """,
            tuple(post_ids)
        )
        replies_map: Dict[str, List[Dict]] = {}
        for row in cursor.fetchall():
            author = row.get('author_name') or f"User #{row['user_id']}"
            replies_map.setdefault(row['post_id'], []).append({
                'id': row['id'],
                'post_id': row['post_id'],
                'user_id': row['user_id'],
                'author': author,
                'author_name': author,
                'content': row['content'],
                'created_at': self._iso(row['created_at']),
                'likes': row.get('likes', 0),
            })
        return replies_map

    def _serialize_post(self, row, replies=None):
        post_replies = replies if replies is not None else []
        author = row.get('author_name') or f"User #{row['user_id']}"
        category = row['category']
        return {
            'id': row['id'],
            'user_id': row['user_id'],
            'author': author,
            'author_name': author,
            'title': row['title'],
            'content': row['content'],
            'category': category,
            'category_name': self.categories.get(category, category.replace('_', ' ').title()),
            'tags': self._serialize_tags(row.get('tags')),
            'created_at': self._iso(row['created_at']),
            'updated_at': self._iso(row['updated_at']),
            'views': row.get('views', 0),
            'likes': row.get('likes', 0),
            'replies': post_replies,
            'replies_count': len(post_replies),
            'is_pinned': bool(row.get('is_pinned', 0)),
            'is_locked': bool(row.get('is_locked', 0)),
        }

    def create_post(self, user_id, title: str, content: str, category: str, tags: List[str] = None) -> Dict:
        """Create a new forum post persisted in MySQL."""
        if category not in self.categories:
            raise ValueError(f"Invalid category: {category}")

        post_id = str(uuid.uuid4())
        clean_tags = [str(t).strip() for t in (tags or []) if str(t).strip()]

        from db import get_cursor
        with get_cursor(dictionary=True, commit=True) as cursor:
            cursor.execute(
                """
                INSERT INTO forum_posts (id, user_id, title, content, category, tags)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (post_id, int(user_id), title.strip(), content.strip(), category, json.dumps(clean_tags))
            )
            cursor.execute(
                """
                SELECT p.*, u.name AS author_name
                FROM forum_posts p
                LEFT JOIN users u ON u.id = p.user_id
                WHERE p.id = %s
                """,
                (post_id,)
            )
            row = cursor.fetchone()
        return self._serialize_post(row, replies=[])

    def get_posts(self, category: str = None, limit: int = 20, offset: int = 0,
                  sort_by: str = 'created_at', tags: List[str] = None) -> List[Dict]:
        """Get forum posts with filtering, sorting, and pagination from MySQL."""
        allowed_sort = {
            'created_at': 'p.created_at DESC',
            'updated_at': 'p.updated_at DESC',
            'views': 'p.views DESC',
            'likes': 'p.likes DESC',
            'title': 'p.title ASC',
        }
        order_clause = allowed_sort.get(sort_by, 'p.created_at DESC')

        where = []
        params = []
        if category:
            where.append("p.category = %s")
            params.append(category)

        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        safe_limit = max(1, min(int(limit), 100))
        safe_offset = max(0, int(offset))

        from db import get_cursor
        with get_cursor(dictionary=True) as cursor:
            cursor.execute(
                f"""
                SELECT p.*, u.name AS author_name
                FROM forum_posts p
                LEFT JOIN users u ON u.id = p.user_id
                {where_sql}
                ORDER BY p.is_pinned DESC, {order_clause}
                LIMIT %s OFFSET %s
                """,
                tuple(params) + (safe_limit, safe_offset)
            )
            rows = cursor.fetchall()
            post_ids = [r['id'] for r in rows]
            replies_map = self._fetch_replies_map(cursor, post_ids)

        posts = [self._serialize_post(r, replies=replies_map.get(r['id'], [])) for r in rows]
        if tags:
            tag_set = {t.lower() for t in tags}
            posts = [p for p in posts if any(t.lower() in tag_set for t in p['tags'])]
        return posts

    def get_post(self, post_id: str, increment_views: bool = True) -> Optional[Dict]:
        """Get a specific post by ID from MySQL."""
        from db import get_cursor
        with get_cursor(dictionary=True, commit=increment_views) as cursor:
            if increment_views:
                cursor.execute("UPDATE forum_posts SET views = views + 1 WHERE id = %s", (post_id,))
            cursor.execute(
                """
                SELECT p.*, u.name AS author_name
                FROM forum_posts p
                LEFT JOIN users u ON u.id = p.user_id
                WHERE p.id = %s
                """,
                (post_id,)
            )
            row = cursor.fetchone()
            if not row:
                return None
            replies_map = self._fetch_replies_map(cursor, [post_id])
        return self._serialize_post(row, replies=replies_map.get(post_id, []))

    def update_post(self, post_id: str, user_id, updates: Dict) -> Optional[Dict]:
        """Update a post owned by the given user."""
        allowed = []
        params = []
        if 'title' in updates:
            allowed.append("title = %s")
            params.append(updates['title'])
        if 'content' in updates:
            allowed.append("content = %s")
            params.append(updates['content'])
        if 'tags' in updates:
            allowed.append("tags = %s")
            params.append(json.dumps(updates['tags'] or []))
        if not allowed:
            return self.get_post(post_id, increment_views=False)

        from db import get_cursor
        with get_cursor(dictionary=True, commit=True) as cursor:
            cursor.execute(
                f"UPDATE forum_posts SET {', '.join(allowed)} WHERE id = %s AND user_id = %s",
                tuple(params) + (post_id, int(user_id))
            )
            if cursor.rowcount == 0:
                return None
        return self.get_post(post_id, increment_views=False)

    def delete_post(self, post_id: str, user_id) -> bool:
        """Delete a post owned by the given user."""
        from db import get_cursor
        with get_cursor(dictionary=True, commit=True) as cursor:
            cursor.execute(
                "DELETE FROM forum_posts WHERE id = %s AND user_id = %s",
                (post_id, int(user_id))
            )
            return cursor.rowcount > 0

    def add_reply(self, post_id: str, user_id, content: str) -> Optional[Dict]:
        """Add a reply to a forum post in MySQL."""
        from db import get_cursor
        reply_id = str(uuid.uuid4())
        with get_cursor(dictionary=True, commit=True) as cursor:
            cursor.execute("SELECT id, is_locked FROM forum_posts WHERE id = %s", (post_id,))
            post_row = cursor.fetchone()
            if not post_row or post_row.get('is_locked'):
                return None

            cursor.execute(
                """
                INSERT INTO forum_replies (id, post_id, user_id, content)
                VALUES (%s, %s, %s, %s)
                """,
                (reply_id, post_id, int(user_id), content.strip())
            )
            cursor.execute("UPDATE forum_posts SET updated_at = CURRENT_TIMESTAMP WHERE id = %s", (post_id,))
            cursor.execute(
                """
                SELECT r.id, r.post_id, r.user_id, r.content, r.likes, r.created_at,
                       u.name AS author_name
                FROM forum_replies r
                LEFT JOIN users u ON u.id = r.user_id
                WHERE r.id = %s
                """,
                (reply_id,)
            )
            row = cursor.fetchone()

        author = row.get('author_name') or f"User #{row['user_id']}"
        return {
            'id': row['id'],
            'post_id': row['post_id'],
            'user_id': row['user_id'],
            'author': author,
            'author_name': author,
            'content': row['content'],
            'created_at': self._iso(row['created_at']),
            'likes': row.get('likes', 0),
        }

    def like_post(self, post_id: str, user_id) -> bool:
        from db import get_cursor
        with get_cursor(dictionary=True, commit=True) as cursor:
            cursor.execute("UPDATE forum_posts SET likes = likes + 1 WHERE id = %s", (post_id,))
            return cursor.rowcount > 0

    def get_forum_stats(self) -> Dict:
        """Compute live forum statistics from MySQL."""
        from db import get_cursor
        with get_cursor(dictionary=True) as cursor:
            cursor.execute(
                """
                SELECT
                  COUNT(*) AS total_posts,
                  COALESCE(SUM(views), 0) AS total_views,
                  COALESCE(SUM(likes), 0) AS total_likes,
                  COUNT(DISTINCT user_id) AS active_users
                FROM forum_posts
                """
            )
            totals = cursor.fetchone() or {}

            cursor.execute("SELECT COUNT(*) AS total_replies FROM forum_replies")
            reply_total = (cursor.fetchone() or {}).get('total_replies', 0)

            cursor.execute(
                """
                SELECT p.category,
                       COUNT(DISTINCT p.id) AS posts,
                       COUNT(r.id) AS replies
                FROM forum_posts p
                LEFT JOIN forum_replies r ON r.post_id = p.id
                GROUP BY p.category
                """
            )
            cat_rows = {row['category']: row for row in cursor.fetchall()}

        category_stats = {
            category: {
                'posts': int(cat_rows.get(category, {}).get('posts', 0)),
                'replies': int(cat_rows.get(category, {}).get('replies', 0)),
            }
            for category in self.categories.keys()
        }

        return {
            'total_posts': int(totals.get('total_posts', 0)),
            'total_replies': int(reply_total),
            'total_views': int(totals.get('total_views', 0)),
            'total_likes': int(totals.get('total_likes', 0)),
            'categories': category_stats,
            'active_users': int(totals.get('active_users', 0)),
        }
