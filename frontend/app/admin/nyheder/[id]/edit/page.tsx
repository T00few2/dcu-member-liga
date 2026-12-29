'use client';

import { useState, useCallback, useEffect } from 'react';
import { useRouter, useParams } from 'next/navigation';
import dynamic from 'next/dynamic';
import { JSONContent } from '@tiptap/react';
import { getPostById, updatePost, generateSlug } from '@/lib/posts';
import { Post } from '@/types/posts';
import { type PostAuthorValue } from '@/lib/postAuthorOptions';
import { useAuth } from '@/lib/auth-context';
import { usePosterAuthorDefault } from '@/hooks/usePosterAuthorDefault';
import PostAuthorSelect from '@/components/admin/PostAuthorSelect';
import CoverImagePositioner from '@/components/admin/CoverImagePositioner';
import { DEFAULT_COVER_POSITION, type CoverPosition } from '@/lib/coverPosition';
import { ref, uploadBytes, getDownloadURL } from 'firebase/storage';
import { storage } from '@/lib/firebase';
import Throbber from '@/components/shared/Throbber';

const BlogEditor = dynamic(() => import('@/components/blog/BlogEditor'), { ssr: false });

export default function EditPostPage() {
    const { id } = useParams<{ id: string }>();
    const { user, isAdmin, loading: authLoading } = useAuth();
    const { value: posterAuthor } = usePosterAuthorDefault();
    const router = useRouter();

    const [post, setPost] = useState<Post | null>(null);
    const [postLoading, setPostLoading] = useState(true);

    const [title, setTitle] = useState('');
    const [slug, setSlug] = useState('');
    const [slugManual, setSlugManual] = useState(true);
    const [tags, setTags] = useState('');
    const [status, setStatus] = useState<'draft' | 'published'>('draft');
    const [coverImageUrl, setCoverImageUrl] = useState<string | null>(null);
    const [coverPosition, setCoverPosition] = useState<CoverPosition>(DEFAULT_COVER_POSITION);
    const [coverUploading, setCoverUploading] = useState(false);
    const [body, setBody] = useState<JSONContent>({ type: 'doc', content: [] });
    const [saving, setSaving] = useState(false);
    const [error, setError] = useState('');
    const [author, setAuthor] = useState<PostAuthorValue | null>(null);
    const resolvedAuthor = author ?? posterAuthor;

    useEffect(() => {
        getPostById(id).then(p => {
            if (!p) { router.replace('/admin'); return; }
            setPost(p);
            setTitle(p.title);
            setSlug(p.slug);
            setTags(p.tags.join(', '));
            setStatus(p.status);
            setCoverImageUrl(p.coverImageUrl);
            setCoverPosition({ x: p.coverPositionX, y: p.coverPositionY });
            setBody(p.body);
            setAuthor({
                authorName: p.authorName,
                authorZwiftId: p.authorZwiftId,
            });
        }).finally(() => setPostLoading(false));
    }, [id, router]);

    const handleTitleChange = (e: React.ChangeEvent<HTMLInputElement>) => {
        const val = e.target.value;
        setTitle(val);
        if (!slugManual) setSlug(generateSlug(val));
    };

    const handleCoverUpload = useCallback(async (e: React.ChangeEvent<HTMLInputElement>) => {
        const file = e.target.files?.[0];
        if (!file) return;
        setCoverUploading(true);
        try {
            const storageRef = ref(storage, `posts/covers/${Date.now()}-${file.name}`);
            const snap = await uploadBytes(storageRef, file);
            setCoverImageUrl(await getDownloadURL(snap.ref));
            setCoverPosition(DEFAULT_COVER_POSITION);
        } finally {
            setCoverUploading(false);
            e.target.value = '';
        }
    }, []);

    const handleSave = async (saveStatus: 'draft' | 'published') => {
        if (!user || !post) return;
        if (!title.trim()) { setError('Titel er påkrævet.'); return; }
        if (!slug.trim()) { setError('Slug er påkrævet.'); return; }

        setSaving(true);
        setError('');
        try {
            await updatePost(post.id, {
                title: title.trim(),
                slug: slug.trim(),
                coverImageUrl,
                coverPositionX: coverPosition.x,
                coverPositionY: coverPosition.y,
                body,
                tags: tags.split(',').map(t => t.trim()).filter(Boolean),
                status: saveStatus,
                authorName: resolvedAuthor.authorName,
                authorZwiftId: resolvedAuthor.authorZwiftId,
            });
            router.push('/admin#nyheder');
        } catch (e) {
            setError('Kunne ikke gemme. Prøv igen.');
            console.error(e);
        } finally {
            setSaving(false);
        }
    };

    if (authLoading || postLoading) return <Throbber size="page" />;
    if (!isAdmin) return null;

    return (
        <div className="max-w-4xl mx-auto mt-8 px-4 pb-16">
            <div className="flex items-center gap-4 mb-6">
                <button onClick={() => router.back()} className="text-sm text-muted-foreground hover:text-foreground transition-colors">← Tilbage</button>
                <h1 className="text-2xl font-bold text-foreground">Rediger indlæg</h1>
                {post?.status === 'published' && (
                    <a href={`/nyheder/${post.slug}`} target="_blank" className="ml-auto text-sm text-primary hover:underline">
                        Vis publiceret →
                    </a>
                )}
            </div>

            <div className="space-y-6">
                {/* Title */}
                <div>
                    <label className="block text-sm font-medium text-foreground mb-1">Titel</label>
                    <input
                        type="text"
                        value={title}
                        onChange={handleTitleChange}
                        className="w-full px-3 py-2 border border-input rounded-lg text-sm bg-background text-foreground focus:outline-none focus:ring-2 focus:ring-ring"
                    />
                </div>

                {/* Slug */}
                <div>
                    <label className="block text-sm font-medium text-foreground mb-1">Slug</label>
                    <input
                        type="text"
                        value={slug}
                        onChange={e => setSlug(e.target.value)}
                        className="w-full px-3 py-2 border border-input rounded-lg text-sm bg-background text-foreground focus:outline-none focus:ring-2 focus:ring-ring font-mono"
                    />
                    <p className="text-xs text-muted-foreground mt-1">URL: /nyheder/{slug}</p>
                </div>

                <PostAuthorSelect
                    poster={posterAuthor}
                    value={resolvedAuthor}
                    onChange={setAuthor}
                />

                {/* Tags */}
                <div>
                    <label className="block text-sm font-medium text-foreground mb-1">Tags <span className="font-normal text-muted-foreground">(kommasepareret)</span></label>
                    <input
                        type="text"
                        value={tags}
                        onChange={e => setTags(e.target.value)}
                        className="w-full px-3 py-2 border border-input rounded-lg text-sm bg-background text-foreground focus:outline-none focus:ring-2 focus:ring-ring"
                    />
                </div>

                {/* Cover image */}
                <div>
                    <label className="block text-sm font-medium text-foreground mb-1">Coverbillede</label>
                    {coverImageUrl ? (
                        <CoverImagePositioner
                            src={coverImageUrl}
                            position={coverPosition}
                            onChange={setCoverPosition}
                            onRemove={() => {
                                setCoverImageUrl(null);
                                setCoverPosition(DEFAULT_COVER_POSITION);
                            }}
                        />
                    ) : (
                        <label className="flex items-center justify-center w-full h-32 border-2 border-dashed border-border rounded-lg cursor-pointer hover:bg-muted/30 transition-colors text-sm text-muted-foreground">
                            {coverUploading ? 'Uploader...' : '+ Upload coverbillede'}
                            <input type="file" accept="image/*" className="hidden" onChange={handleCoverUpload} disabled={coverUploading} />
                        </label>
                    )}
                </div>

                {/* Body */}
                <div>
                    <label className="block text-sm font-medium text-foreground mb-1">Indhold</label>
                    <BlogEditor initialContent={body} onChange={setBody} />
                </div>

                {/* Actions */}
                <div className="flex items-center gap-3 pt-2">
                    {error && <span className="text-sm text-destructive flex-1">{error}</span>}
                    <div className="flex gap-3 ml-auto">
                        {status === 'published' ? (
                            <button
                                onClick={() => handleSave('draft')}
                                disabled={saving}
                                className="px-4 py-2 border border-border rounded-lg text-sm font-medium hover:bg-muted/60 disabled:opacity-50 transition-colors"
                            >
                                Gem som kladde
                            </button>
                        ) : null}
                        <button
                            onClick={() => handleSave(status === 'published' ? 'published' : 'draft')}
                            disabled={saving}
                            className="px-4 py-2 border border-border rounded-lg text-sm font-medium hover:bg-muted/60 disabled:opacity-50 transition-colors"
                        >
                            {saving ? 'Gemmer...' : 'Gem kladde'}
                        </button>
                        <button
                            onClick={() => handleSave('published')}
                            disabled={saving}
                            className="bg-primary text-primary-foreground px-4 py-2 rounded-lg text-sm font-medium hover:opacity-90 disabled:opacity-50 transition-opacity"
                        >
                            {saving ? 'Gemmer...' : status === 'published' ? 'Gem ændringer' : 'Publicer'}
                        </button>
                    </div>
                </div>
            </div>
        </div>
    );
}
