/*
 * Roland PNC-1100 user-mode printer driver (graphics + UI in one DLL).
 *
 * Applications print normally (GDI). GDI hands this driver the vector paths
 * (lines, curves, filled shapes, TrueType text outlines). The driver turns every
 * outline into a CAMM-GL (HP-GL style) cut path and writes it to the port.
 *
 * Resolution is 1016 dpi so 1 device pixel = 0.025 mm = 1 CAMM-GL unit.
 */
#define UNICODE
#define _UNICODE
#include <windows.h>
#include <winddi.h>
#include <winspool.h>
#include <compstui.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <limits.h>
#include <stddef.h>
#ifndef CDM_DRIVER_DEFAULT
#define CDM_CONVERT 0x01
#define CDM_CONVERT351 0x02
#define CDM_DRIVER_DEFAULT 0x04
#endif

#define DPI 1016
#define DRV_VERSION 0x0100

/* ---------------- paper sizes (tenths of mm) ---------------- */
typedef struct { WORD id; const WCHAR *name; LONG w10, h10; } PAPER;
static const PAPER g_papers[] = {
    { DMPAPER_A4, L"A4", 2100, 2970 },
    { DMPAPER_A3, L"A3", 2970, 4200 },
    { DMPAPER_A2, L"A2", 4200, 5940 },
};
#define NPAPERS (sizeof(g_papers) / sizeof(g_papers[0]))
#define DEFAULT_PAPER 1 /* A3 */

/* ---------------- shared DEVMODE helpers ---------------- */
static void default_devmode(DEVMODEW *dm, LPCWSTR name)
{
    ZeroMemory(dm, sizeof(*dm));
    if (name) lstrcpynW(dm->dmDeviceName, name, CCHDEVICENAME);
    dm->dmSpecVersion = DM_SPECVERSION;
    dm->dmDriverVersion = DRV_VERSION;
    dm->dmSize = sizeof(DEVMODEW);
    dm->dmFields = DM_ORIENTATION | DM_PAPERSIZE | DM_PAPERLENGTH | DM_PAPERWIDTH |
                   DM_COPIES | DM_PRINTQUALITY | DM_YRESOLUTION | DM_SCALE | DM_COLOR;
    dm->dmOrientation = DMORIENT_PORTRAIT;
    dm->dmPaperSize = g_papers[DEFAULT_PAPER].id;
    dm->dmPaperWidth = (short)g_papers[DEFAULT_PAPER].w10;
    dm->dmPaperLength = (short)g_papers[DEFAULT_PAPER].h10;
    dm->dmScale = 100;
    dm->dmCopies = 1;
    dm->dmPrintQuality = DPI;
    dm->dmYResolution = DPI;
    dm->dmColor = DMCOLOR_MONOCHROME;
}

/* merge the public fields of src into dst (dst already holds defaults) */
static void merge_devmode(DEVMODEW *dst, const DEVMODEW *src)
{
    if (!src || src->dmSize < offsetof(DEVMODEW, dmFormName)) return;
    if (src->dmFields & DM_ORIENTATION &&
        (src->dmOrientation == DMORIENT_PORTRAIT || src->dmOrientation == DMORIENT_LANDSCAPE))
        dst->dmOrientation = src->dmOrientation;
    if (src->dmFields & DM_PAPERSIZE) {
        for (unsigned i = 0; i < NPAPERS; i++)
            if (g_papers[i].id == src->dmPaperSize) {
                dst->dmPaperSize = src->dmPaperSize;
                dst->dmPaperWidth = (short)g_papers[i].w10;
                dst->dmPaperLength = (short)g_papers[i].h10;
            }
        if (src->dmPaperSize == DMPAPER_USER && (src->dmFields & DM_PAPERWIDTH) &&
            (src->dmFields & DM_PAPERLENGTH) && src->dmPaperWidth > 100 && src->dmPaperLength > 100) {
            dst->dmPaperSize = DMPAPER_USER;
            dst->dmPaperWidth = src->dmPaperWidth;
            dst->dmPaperLength = src->dmPaperLength;
        }
    }
    if (src->dmFields & DM_COPIES && src->dmCopies > 0) dst->dmCopies = src->dmCopies;
}

static void page_size_px(const DEVMODEW *dm, LONG *cx, LONG *cy)
{
    LONG w = dm->dmPaperWidth, h = dm->dmPaperLength; /* tenths of mm */
    if (dm->dmOrientation == DMORIENT_LANDSCAPE) { LONG t = w; w = h; h = t; }
    *cx = (LONG)((double)w * DPI / 254.0);
    *cy = (LONG)((double)h * DPI / 254.0);
}

/* ---------------- cut path buffer ---------------- */
typedef struct { LONG x, y; } PT;
typedef struct { int start, count; LONG minx, miny, maxx, maxy; } POLY;

typedef struct {
    HANDLE hPrinter;
    HDEV hdev;
    HSURF hsurf;
    HPALETTE hpal;
    LONG cx, cy;
    PT *pts; int npts, cappts;
    POLY *polys; int npolys, cappolys;
    int curStart; /* index of first point of open subpath, -1 none */
} PDEV;

static void pt_push(PDEV *p, LONG x, LONG y)
{
    if (p->npts == p->cappts) {
        p->cappts = p->cappts ? p->cappts * 2 : 4096;
        p->pts = (PT *)realloc(p->pts, p->cappts * sizeof(PT));
    }
    if (p->npts > p->curStart && p->curStart >= 0) {
        PT *last = &p->pts[p->npts - 1];
        if (last->x == x && last->y == y) return; /* drop duplicates */
    }
    p->pts[p->npts].x = x;
    p->pts[p->npts].y = y;
    p->npts++;
}

static void sub_begin(PDEV *p) { p->curStart = p->npts; }

static void sub_end(PDEV *p, BOOL close)
{
    if (p->curStart < 0) return;
    int n = p->npts - p->curStart;
    if (n >= 2) {
        if (close) {
            PT f = p->pts[p->curStart], l = p->pts[p->npts - 1];
            if (f.x != l.x || f.y != l.y) { pt_push(p, f.x, f.y); n++; }
        }
        if (p->npolys == p->cappolys) {
            p->cappolys = p->cappolys ? p->cappolys * 2 : 256;
            p->polys = (POLY *)realloc(p->polys, p->cappolys * sizeof(POLY));
        }
        POLY *pl = &p->polys[p->npolys++];
        pl->start = p->curStart;
        pl->count = n;
        pl->minx = pl->miny = LONG_MAX;
        pl->maxx = pl->maxy = LONG_MIN;
        for (int i = 0; i < n; i++) {
            PT q = p->pts[p->curStart + i];
            if (q.x < pl->minx) pl->minx = q.x;
            if (q.y < pl->miny) pl->miny = q.y;
            if (q.x > pl->maxx) pl->maxx = q.x;
            if (q.y > pl->maxy) pl->maxy = q.y;
        }
    } else {
        p->npts = p->curStart;
    }
    p->curStart = -1;
}

/* FIX (28.4) device coordinates -> plotter units, flipping Y so the origin is bottom-left */
static void add_fix(PDEV *p, FIX x, FIX y, LONG ox, LONG oy)
{
    LONG px = (x + 8) / 16 + ox;
    LONG py = (y + 8) / 16 + oy;
    pt_push(p, px, p->cy - py);
}

static void add_pathobj(PDEV *p, PATHOBJ *ppo, LONG ox, LONG oy, BOOL forceClose)
{
    PATHDATA pd;
    BOOL more;
    POINTFIX cur = { 0, 0 };
    if (!ppo) return;
    PATHOBJ_vEnumStart(ppo);
    do {
        more = PATHOBJ_bEnum(ppo, &pd);
        ULONG i = 0;
        if (pd.flags & PD_BEGINSUBPATH) {
            sub_end(p, forceClose);
            sub_begin(p);
            if (pd.count > 0) {
                cur = pd.pptfx[0];
                add_fix(p, cur.x, cur.y, ox, oy);
                i = 1;
            }
        } else if (p->curStart < 0) {
            sub_begin(p);
        }
        if (pd.flags & PD_BEZIERS) {
            while (i + 2 < pd.count) {
                POINTFIX a = cur, b = pd.pptfx[i], c = pd.pptfx[i + 1], d = pd.pptfx[i + 2];
                double len = (abs(b.x - a.x) + abs(c.x - b.x) + abs(d.x - c.x) +
                              abs(b.y - a.y) + abs(c.y - b.y) + abs(d.y - c.y)) / 16.0;
                int steps = (int)(len / 8.0); /* ~0.2 mm segments */
                if (steps < 4) steps = 4;
                if (steps > 200) steps = 200;
                for (int s = 1; s <= steps; s++) {
                    double t = (double)s / steps, u = 1 - t;
                    double fx = u * u * u * a.x + 3 * u * u * t * b.x + 3 * u * t * t * c.x + t * t * t * d.x;
                    double fy = u * u * u * a.y + 3 * u * u * t * b.y + 3 * u * t * t * c.y + t * t * t * d.y;
                    add_fix(p, (FIX)fx, (FIX)fy, ox, oy);
                }
                cur = d;
                i += 3;
            }
        } else {
            for (; i < pd.count; i++) {
                cur = pd.pptfx[i];
                add_fix(p, cur.x, cur.y, ox, oy);
            }
        }
        if (pd.flags & PD_ENDSUBPATH)
            sub_end(p, forceClose || (pd.flags & PD_CLOSEFIGURE));
    } while (more);
    sub_end(p, forceClose);
}

static void page_reset(PDEV *p)
{
    p->npts = 0;
    p->npolys = 0;
    p->curStart = -1;
}

static int cmp_area(const void *a, const void *b)
{
    const POLY *x = (const POLY *)a, *y = (const POLY *)b;
    double ax = (double)(x->maxx - x->minx) * (x->maxy - x->miny);
    double ay = (double)(y->maxx - y->minx) * (y->maxy - y->miny);
    return ax < ay ? -1 : ax > ay ? 1 : 0;
}

typedef struct { char *buf; size_t len, cap; } SB;
static void sb_add(SB *s, const char *t)
{
    size_t n = strlen(t);
    if (s->len + n + 1 > s->cap) {
        s->cap = (s->len + n + 1) * 2;
        s->buf = (char *)realloc(s->buf, s->cap);
    }
    memcpy(s->buf + s->len, t, n + 1);
    s->len += n;
}

static void page_send(PDEV *p)
{
    if (p->npolys == 0) return;
    /* drop page-sized frames (backgrounds, page borders) */
    int w = 0;
    for (int i = 0; i < p->npolys; i++) {
        POLY *pl = &p->polys[i];
        BOOL frame = pl->count <= 6 &&
                     (pl->maxx - pl->minx) >= p->cx * 98 / 100 &&
                     (pl->maxy - pl->miny) >= p->cy * 98 / 100;
        if (!frame) p->polys[w++] = *pl;
    }
    p->npolys = w;
    if (!w) return;
    LONG minx = LONG_MAX, miny = LONG_MAX;
    for (int i = 0; i < w; i++) {
        if (p->polys[i].minx < minx) minx = p->polys[i].minx;
        if (p->polys[i].miny < miny) miny = p->polys[i].miny;
    }
    qsort(p->polys, w, sizeof(POLY), cmp_area); /* inner/small shapes first */
    SB s = { 0 };
    char tmp[64];
    sb_add(&s, "IN;PA;");
    for (int i = 0; i < w; i++) {
        POLY *pl = &p->polys[i];
        PT *q = &p->pts[pl->start];
        sprintf(tmp, "PU%ld,%ld;", q[0].x - minx, q[0].y - miny);
        sb_add(&s, tmp);
        for (int k = 1; k < pl->count; k++) {
            sprintf(tmp, "%s%ld,%ld", ((k - 1) % 100 == 0) ? "PD" : ",", q[k].x - minx, q[k].y - miny);
            sb_add(&s, tmp);
            if (k % 100 == 0 || k == pl->count - 1) sb_add(&s, ";");
        }
    }
    sb_add(&s, "PU0,0;");
    DWORD written = 0;
    WritePrinter(p->hPrinter, s.buf, (DWORD)s.len, &written);
    free(s.buf);
}

/* ---------------- DDI graphics entry points ---------------- */

BOOL APIENTRY DrvQueryDriverInfo(DWORD dwMode, PVOID pBuffer, DWORD cbBuf, PDWORD pcbNeeded)
{
    if (dwMode == DRVQUERY_USERMODE) {
        if (pcbNeeded) *pcbNeeded = sizeof(DWORD);
        if (!pBuffer || cbBuf < sizeof(DWORD)) { SetLastError(ERROR_INSUFFICIENT_BUFFER); return FALSE; }
        *(DWORD *)pBuffer = TRUE;
        return TRUE;
    }
    SetLastError(ERROR_INVALID_PARAMETER);
    return FALSE;
}

DHPDEV APIENTRY DrvEnablePDEV(DEVMODEW *pdm, LPWSTR pwszLogAddress, ULONG cPat, HSURF *phsurfPatterns,
                              ULONG cjCaps, ULONG *pdevcaps, ULONG cjDevInfo, DEVINFO *pdi, HDEV hdev,
                              LPWSTR pwszDeviceName, HANDLE hDriver)
{
    (void)pwszLogAddress; (void)cPat; (void)phsurfPatterns; (void)hdev;
    PDEV *p = (PDEV *)calloc(1, sizeof(PDEV));
    if (!p) return NULL;
    p->hPrinter = hDriver;
    p->curStart = -1;
    DEVMODEW dm;
    default_devmode(&dm, pwszDeviceName);
    merge_devmode(&dm, pdm);
    page_size_px(&dm, &p->cx, &p->cy);

    GDIINFO gi;
    ZeroMemory(&gi, sizeof(gi));
    gi.ulVersion = GDI_DRIVER_VERSION;
    gi.ulTechnology = DT_RASPRINTER;
    gi.ulHorzSize = (ULONG)(p->cx * 25.4 / DPI);
    gi.ulVertSize = (ULONG)(p->cy * 25.4 / DPI);
    gi.ulHorzRes = p->cx;
    gi.ulVertRes = p->cy;
    gi.cBitsPixel = 24;
    gi.cPlanes = 1;
    gi.ulNumColors = (ULONG)-1;
    gi.flRaster = 0;
    gi.ulLogPixelsX = DPI;
    gi.ulLogPixelsY = DPI;
    gi.flTextCaps = 0;
    gi.ulDACRed = gi.ulDACGreen = gi.ulDACBlue = 8;
    gi.ulAspectX = gi.ulAspectY = DPI;
    gi.ulAspectXY = (ULONG)(DPI * 1.41421356);
    gi.xStyleStep = gi.yStyleStep = 1;
    gi.denStyleStep = DPI / 50;
    gi.szlPhysSize.cx = p->cx;
    gi.szlPhysSize.cy = p->cy;
    gi.ciDevice.Red.x = 6700;   gi.ciDevice.Red.y = 3300;   gi.ciDevice.Red.Y = 0;
    gi.ciDevice.Green.x = 2100; gi.ciDevice.Green.y = 7100; gi.ciDevice.Green.Y = 0;
    gi.ciDevice.Blue.x = 1400;  gi.ciDevice.Blue.y = 800;   gi.ciDevice.Blue.Y = 0;
    gi.ciDevice.AlignmentWhite.x = 3127; gi.ciDevice.AlignmentWhite.y = 3290; gi.ciDevice.AlignmentWhite.Y = 0;
    gi.ciDevice.RedGamma = gi.ciDevice.GreenGamma = gi.ciDevice.BlueGamma = 20000;
    gi.ciDevice.MagentaInCyanDye = gi.ciDevice.YellowInCyanDye = 0;
    gi.ciDevice.CyanInMagentaDye = gi.ciDevice.YellowInMagentaDye = 0;
    gi.ciDevice.CyanInYellowDye = gi.ciDevice.MagentaInYellowDye = 0;
    gi.ulDevicePelsDPI = DPI;
    gi.ulPrimaryOrder = PRIMARY_ORDER_CBA;
    gi.ulHTPatternSize = HT_PATSIZE_DEFAULT;
    gi.ulHTOutputFormat = HT_FORMAT_24BPP;
    gi.flHTFlags = HT_FLAG_HAS_BLACK_DYE;
    memcpy(pdevcaps, &gi, cjCaps < sizeof(gi) ? cjCaps : sizeof(gi));

    DEVINFO di;
    ZeroMemory(&di, sizeof(di));
    di.flGraphicsCaps = GCAPS_ALTERNATEFILL | GCAPS_WINDINGFILL | GCAPS_BEZIERS;
    di.iDitherFormat = BMF_24BPP;
    di.hpalDefault = p->hpal = EngCreatePalette(PAL_BGR, 0, NULL, 0, 0, 0);
    memcpy(pdi, &di, cjDevInfo < sizeof(di) ? cjDevInfo : sizeof(di));
    return (DHPDEV)p;
}

VOID APIENTRY DrvCompletePDEV(DHPDEV dhpdev, HDEV hdev) { ((PDEV *)dhpdev)->hdev = hdev; }

VOID APIENTRY DrvDisablePDEV(DHPDEV dhpdev)
{
    PDEV *p = (PDEV *)dhpdev;
    if (!p) return;
    if (p->hpal) EngDeletePalette(p->hpal);
    free(p->pts);
    free(p->polys);
    free(p);
}

HSURF APIENTRY DrvEnableSurface(DHPDEV dhpdev)
{
    PDEV *p = (PDEV *)dhpdev;
    SIZEL sz = { p->cx, p->cy };
    p->hsurf = EngCreateDeviceSurface((DHSURF)p, sz, BMF_24BPP);
    if (!p->hsurf) return NULL;
    if (!EngAssociateSurface(p->hsurf, p->hdev,
                             HOOK_BITBLT | HOOK_STRETCHBLT | HOOK_COPYBITS | HOOK_TEXTOUT |
                             HOOK_STROKEPATH | HOOK_FILLPATH | HOOK_STROKEANDFILLPATH | HOOK_LINETO)) {
        EngDeleteSurface(p->hsurf);
        p->hsurf = NULL;
        return NULL;
    }
    return p->hsurf;
}

VOID APIENTRY DrvDisableSurface(DHPDEV dhpdev)
{
    PDEV *p = (PDEV *)dhpdev;
    if (p->hsurf) EngDeleteSurface(p->hsurf);
    p->hsurf = NULL;
}

BOOL APIENTRY DrvStartDoc(SURFOBJ *pso, LPWSTR pwszDocName, DWORD dwJobId)
{
    (void)pwszDocName; (void)dwJobId;
    page_reset((PDEV *)pso->dhpdev);
    return TRUE;
}
BOOL APIENTRY DrvStartPage(SURFOBJ *pso) { page_reset((PDEV *)pso->dhpdev); return TRUE; }
BOOL APIENTRY DrvSendPage(SURFOBJ *pso)
{
    PDEV *p = (PDEV *)pso->dhpdev;
    page_send(p);
    page_reset(p);
    return TRUE;
}
BOOL APIENTRY DrvEndDoc(SURFOBJ *pso, FLONG fl) { (void)pso; (void)fl; return TRUE; }

BOOL APIENTRY DrvStrokePath(SURFOBJ *pso, PATHOBJ *ppo, CLIPOBJ *pco, XFORMOBJ *pxo, BRUSHOBJ *pbo,
                            POINTL *pptlBrushOrg, LINEATTRS *plineattrs, MIX mix)
{
    (void)pco; (void)pxo; (void)pbo; (void)pptlBrushOrg; (void)plineattrs; (void)mix;
    add_pathobj((PDEV *)pso->dhpdev, ppo, 0, 0, FALSE);
    return TRUE;
}

BOOL APIENTRY DrvFillPath(SURFOBJ *pso, PATHOBJ *ppo, CLIPOBJ *pco, BRUSHOBJ *pbo, POINTL *pptlBrushOrg,
                          MIX mix, FLONG flOptions)
{
    (void)pco; (void)pbo; (void)pptlBrushOrg; (void)mix; (void)flOptions;
    add_pathobj((PDEV *)pso->dhpdev, ppo, 0, 0, TRUE);
    return TRUE;
}

BOOL APIENTRY DrvStrokeAndFillPath(SURFOBJ *pso, PATHOBJ *ppo, CLIPOBJ *pco, XFORMOBJ *pxo, BRUSHOBJ *pboStroke,
                                   LINEATTRS *plineattrs, BRUSHOBJ *pboFill, POINTL *pptlBrushOrg, MIX mixFill,
                                   FLONG flOptions)
{
    (void)pco; (void)pxo; (void)pboStroke; (void)plineattrs; (void)pboFill; (void)pptlBrushOrg;
    (void)mixFill; (void)flOptions;
    add_pathobj((PDEV *)pso->dhpdev, ppo, 0, 0, TRUE);
    return TRUE;
}

BOOL APIENTRY DrvLineTo(SURFOBJ *pso, CLIPOBJ *pco, BRUSHOBJ *pbo, LONG x1, LONG y1, LONG x2, LONG y2,
                        RECTL *prclBounds, MIX mix)
{
    (void)pco; (void)pbo; (void)prclBounds; (void)mix;
    PDEV *p = (PDEV *)pso->dhpdev;
    sub_end(p, FALSE);
    sub_begin(p);
    pt_push(p, x1, p->cy - y1);
    pt_push(p, x2, p->cy - y2);
    sub_end(p, FALSE);
    return TRUE;
}

BOOL APIENTRY DrvTextOut(SURFOBJ *pso, STROBJ *pstro, FONTOBJ *pfo, CLIPOBJ *pco, RECTL *prclExtra,
                         RECTL *prclOpaque, BRUSHOBJ *pboFore, BRUSHOBJ *pboOpaque, POINTL *pptlOrg, MIX mix)
{
    (void)pco; (void)prclExtra; (void)prclOpaque; (void)pboFore; (void)pboOpaque; (void)pptlOrg; (void)mix;
    PDEV *p = (PDEV *)pso->dhpdev;
    if (!pstro || !pfo) return TRUE;
    ULONG c;
    GLYPHPOS *pgp;
    BOOL more;
    STROBJ_vEnumStart(pstro);
    do {
        more = STROBJ_bEnum(pstro, &c, &pgp);
        for (ULONG i = 0; i < c; i++) {
            HGLYPH hg = pgp[i].hg;
            PVOID pv = NULL;
            if (FONTOBJ_cGetGlyphs(pfo, FO_PATHOBJ, 1, &hg, &pv) == 1 && pv)
                add_pathobj(p, (PATHOBJ *)pv, pgp[i].ptl.x, pgp[i].ptl.y, TRUE);
        }
    } while (more);
    return TRUE;
}

/* raster operations are not cuttable: accept and ignore */
BOOL APIENTRY DrvBitBlt(SURFOBJ *a, SURFOBJ *b, SURFOBJ *c, CLIPOBJ *d, XLATEOBJ *e, RECTL *f, POINTL *g,
                        POINTL *h, BRUSHOBJ *i, POINTL *j, ROP4 k)
{ (void)a;(void)b;(void)c;(void)d;(void)e;(void)f;(void)g;(void)h;(void)i;(void)j;(void)k; return TRUE; }
BOOL APIENTRY DrvCopyBits(SURFOBJ *a, SURFOBJ *b, CLIPOBJ *c, XLATEOBJ *d, RECTL *e, POINTL *f)
{ (void)a;(void)b;(void)c;(void)d;(void)e;(void)f; return TRUE; }
BOOL APIENTRY DrvStretchBlt(SURFOBJ *a, SURFOBJ *b, SURFOBJ *c, CLIPOBJ *d, XLATEOBJ *e, COLORADJUSTMENT *f,
                            POINTL *g, RECTL *h, RECTL *i, POINTL *j, ULONG k)
{ (void)a;(void)b;(void)c;(void)d;(void)e;(void)f;(void)g;(void)h;(void)i;(void)j;(void)k; return TRUE; }

static DRVFN g_fn[] = {
    { INDEX_DrvEnablePDEV, (PFN)DrvEnablePDEV },
    { INDEX_DrvCompletePDEV, (PFN)DrvCompletePDEV },
    { INDEX_DrvDisablePDEV, (PFN)DrvDisablePDEV },
    { INDEX_DrvEnableSurface, (PFN)DrvEnableSurface },
    { INDEX_DrvDisableSurface, (PFN)DrvDisableSurface },
    { INDEX_DrvStartDoc, (PFN)DrvStartDoc },
    { INDEX_DrvEndDoc, (PFN)DrvEndDoc },
    { INDEX_DrvStartPage, (PFN)DrvStartPage },
    { INDEX_DrvSendPage, (PFN)DrvSendPage },
    { INDEX_DrvStrokePath, (PFN)DrvStrokePath },
    { INDEX_DrvFillPath, (PFN)DrvFillPath },
    { INDEX_DrvStrokeAndFillPath, (PFN)DrvStrokeAndFillPath },
    { INDEX_DrvLineTo, (PFN)DrvLineTo },
    { INDEX_DrvTextOut, (PFN)DrvTextOut },
    { INDEX_DrvBitBlt, (PFN)DrvBitBlt },
    { INDEX_DrvCopyBits, (PFN)DrvCopyBits },
    { INDEX_DrvStretchBlt, (PFN)DrvStretchBlt },
};

BOOL APIENTRY DrvEnableDriver(ULONG iEngineVersion, ULONG cj, DRVENABLEDATA *pded)
{
    (void)iEngineVersion;
    if (cj < sizeof(DRVENABLEDATA)) return FALSE;
    pded->iDriverVersion = DDI_DRIVER_VERSION_NT5;
    pded->c = sizeof(g_fn) / sizeof(g_fn[0]);
    pded->pdrvfn = g_fn;
    return TRUE;
}

VOID APIENTRY DrvDisableDriver(VOID) {}

/* ---------------- printer UI entry points ---------------- */

typedef struct {
    WORD cbSize;
    WORD Reserved;
    HANDLE hPrinter;
    LPWSTR pszPrinterName;
    PDEVMODEW pdmIn;
    PDEVMODEW pdmOut;
    DWORD cbOut;
    DWORD fMode;
} DOCPROPHDR;

LONG APIENTRY DrvDocumentPropertySheets(PPROPSHEETUI_INFO pPSUIInfo, LPARAM lParam)
{
    if (pPSUIInfo) {
        /* no property pages: paper size is chosen in the application */
        pPSUIInfo->Result = CPSUI_OK;
        return 1;
    }
    DOCPROPHDR *h = (DOCPROPHDR *)lParam;
    if (!h) return -1;
    if (h->fMode == 0 || !h->pdmOut) {
        h->cbOut = sizeof(DEVMODEW);
        return (LONG)sizeof(DEVMODEW);
    }
    DEVMODEW dm;
    default_devmode(&dm, h->pszPrinterName);
    if (h->fMode & DM_IN_BUFFER) merge_devmode(&dm, h->pdmIn);
    if (h->fMode & DM_OUT_BUFFER) memcpy(h->pdmOut, &dm, sizeof(dm));
    return 1; /* IDOK */
}

LONG APIENTRY DrvDevicePropertySheets(PPROPSHEETUI_INFO pPSUIInfo, LPARAM lParam)
{
    (void)lParam;
    if (pPSUIInfo) pPSUIInfo->Result = CPSUI_OK;
    return 1;
}

BOOL APIENTRY DrvConvertDevMode(LPWSTR pPrinterName, PDEVMODEW pdmIn, PDEVMODEW pdmOut, PLONG pcbNeeded,
                                DWORD fMode)
{
    if (!pcbNeeded) { SetLastError(ERROR_INVALID_PARAMETER); return FALSE; }
    if (!pdmOut || *pcbNeeded < (LONG)sizeof(DEVMODEW)) {
        *pcbNeeded = sizeof(DEVMODEW);
        SetLastError(ERROR_INSUFFICIENT_BUFFER);
        return FALSE;
    }
    DEVMODEW dm;
    default_devmode(&dm, pPrinterName);
    if (fMode != CDM_DRIVER_DEFAULT) merge_devmode(&dm, pdmIn);
    memcpy(pdmOut, &dm, sizeof(dm));
    *pcbNeeded = sizeof(DEVMODEW);
    return TRUE;
}

DWORD APIENTRY DrvDeviceCapabilities(HANDLE hPrinter, PWSTR pDeviceName, WORD iDevCap, PVOID pvOutput,
                                     PDEVMODEW pDevMode)
{
    (void)hPrinter;
    DEVMODEW dm;
    default_devmode(&dm, pDeviceName);
    merge_devmode(&dm, pDevMode);
    unsigned i;
    switch (iDevCap) {
    case DC_FIELDS: return dm.dmFields;
    case DC_PAPERS:
        if (pvOutput) for (i = 0; i < NPAPERS; i++) ((WORD *)pvOutput)[i] = g_papers[i].id;
        return NPAPERS;
    case DC_PAPERNAMES:
        if (pvOutput) for (i = 0; i < NPAPERS; i++) lstrcpynW((WCHAR *)pvOutput + i * 64, g_papers[i].name, 64);
        return NPAPERS;
    case DC_PAPERSIZE:
        if (pvOutput) for (i = 0; i < NPAPERS; i++) {
            ((POINT *)pvOutput)[i].x = g_papers[i].w10;
            ((POINT *)pvOutput)[i].y = g_papers[i].h10;
        }
        return NPAPERS;
    case DC_MINEXTENT: return MAKELONG(100, 100);
    case DC_MAXEXTENT: return MAKELONG(6100, 32000);
    case DC_BINS:
        if (pvOutput) *(WORD *)pvOutput = DMBIN_ONLYONE;
        return 1;
    case DC_BINNAMES:
        if (pvOutput) lstrcpynW((WCHAR *)pvOutput, L"Roll", 24);
        return 1;
    case DC_SIZE: return sizeof(DEVMODEW);
    case DC_EXTRA: return 0;
    case DC_VERSION: return DM_SPECVERSION;
    case DC_DRIVER: return DRV_VERSION;
    case DC_ORIENTATION: return 90;
    case DC_COPIES: return 1;
    case DC_DUPLEX: return 0;
    case DC_TRUETYPE: return DCTT_DOWNLOAD;
    case DC_COLORDEVICE: return 0;
    case DC_ENUMRESOLUTIONS:
        if (pvOutput) { ((LONG *)pvOutput)[0] = DPI; ((LONG *)pvOutput)[1] = DPI; }
        return 1;
    case DC_MEDIAREADY:
        if (pvOutput) lstrcpynW((WCHAR *)pvOutput, g_papers[DEFAULT_PAPER].name, 64);
        return 1;
    default: return 0;
    }
}

BOOL WINAPI DllMain(HINSTANCE h, DWORD r, LPVOID p) { (void)h; (void)r; (void)p; return TRUE; }
