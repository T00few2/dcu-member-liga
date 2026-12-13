import { JSONContent } from '@tiptap/react';
import type { ReactionCounts } from '@/lib/postReactions';

export interface Post {
    id: string;
    title: string;
    slug: string;
    coverImageUrl: string | null;
    /** Horizontal crop anchor for the news card, 0–100. 50 is center. */
    coverPositionX: number;
    /** Vertical crop anchor for the news card, 0–100. 0 shows the top of the photo. */
    coverPositionY: number;
    body: JSONContent;
    tags: string[];
    status: 'draft' | 'published';
    authorUid: string;
    authorName: string;
    /** Zwift ID when the byline is a participant; null when posting as the signed-in admin. */
    authorZwiftId: string | null;
    publishedAt: string | null;
    createdAt: string;
    updatedAt: string;
    commentCount: number;
    /** Emoji reaction totals; keys nobody used are left out. */
    reactionCounts: ReactionCounts;
}

export interface Comment {
    id: string;
    postId: string;
    uid: string;
    displayName: string;
    body: string;
    createdAt: string;
    parentId: string | null;
    reported: boolean;
}
