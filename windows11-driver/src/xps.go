package main

// Converts an XPS / OpenXPS print job into CAMM-GL cut paths.
// XPS units are 1/96 inch; CAMM-GL units are 0.025 mm (1016 per inch).

import (
	"archive/zip"
	"bytes"
	"encoding/xml"
	"fmt"
	"io"
	"math"
	"regexp"
	"sort"
	"strconv"
	"strings"
)

const xpsToPlot = 1016.0 / 96.0

type pt struct{ X, Y float64 }
type poly []pt

type mat [6]float64 // m11 m12 m21 m22 dx dy

var identity = mat{1, 0, 0, 1, 0, 0}

func (a mat) apply(p pt) pt {
	return pt{p.X*a[0] + p.Y*a[2] + a[4], p.X*a[1] + p.Y*a[3] + a[5]}
}

// a then b
func mul(a, b mat) mat {
	return mat{
		a[0]*b[0] + a[1]*b[2], a[0]*b[1] + a[1]*b[3],
		a[2]*b[0] + a[3]*b[2], a[2]*b[1] + a[3]*b[3],
		a[4]*b[0] + a[5]*b[2] + b[4], a[4]*b[1] + a[5]*b[3] + b[5],
	}
}

func parseMat(s string) (mat, bool) {
	f := splitNums(s)
	if len(f) != 6 {
		return identity, false
	}
	return mat{f[0], f[1], f[2], f[3], f[4], f[5]}, true
}

var numRe = regexp.MustCompile(`[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?`)

func splitNums(s string) []float64 {
	var out []float64
	for _, m := range numRe.FindAllString(s, -1) {
		if v, err := strconv.ParseFloat(m, 64); err == nil {
			out = append(out, v)
		}
	}
	return out
}

// ---------- geometry ----------

type figure struct {
	pts    poly
	closed bool
}

type geomBuilder struct {
	figs []figure
	cur  *figure
	pos  pt
}

func (g *geomBuilder) move(p pt) {
	g.end()
	g.figs = append(g.figs, figure{pts: poly{p}})
	g.cur = &g.figs[len(g.figs)-1]
	g.pos = p
}
func (g *geomBuilder) line(p pt) {
	if g.cur == nil {
		g.move(g.pos)
	}
	g.cur.pts = append(g.cur.pts, p)
	g.pos = p
}
func (g *geomBuilder) close() {
	if g.cur != nil {
		g.cur.closed = true
		g.pos = g.cur.pts[0]
		g.cur = nil
	}
}
func (g *geomBuilder) end() { g.cur = nil }

func steps(a, b pt, extra ...pt) int {
	l := math.Hypot(b.X-a.X, b.Y-a.Y)
	prev := b
	for _, e := range extra {
		l += math.Hypot(e.X-prev.X, e.Y-prev.Y)
		prev = e
	}
	n := int(l * xpsToPlot / 8) // ~0.2 mm segments
	if n < 4 {
		n = 4
	}
	if n > 200 {
		n = 200
	}
	return n
}

func (g *geomBuilder) cubic(c1, c2, e pt) {
	s := g.pos
	n := steps(s, c1, c2, e)
	for i := 1; i <= n; i++ {
		t := float64(i) / float64(n)
		u := 1 - t
		g.line(pt{
			u*u*u*s.X + 3*u*u*t*c1.X + 3*u*t*t*c2.X + t*t*t*e.X,
			u*u*u*s.Y + 3*u*u*t*c1.Y + 3*u*t*t*c2.Y + t*t*t*e.Y,
		})
	}
}

func (g *geomBuilder) quad(c, e pt) {
	s := g.pos
	n := steps(s, c, e)
	for i := 1; i <= n; i++ {
		t := float64(i) / float64(n)
		u := 1 - t
		g.line(pt{u*u*s.X + 2*u*t*c.X + t*t*e.X, u*u*s.Y + 2*u*t*c.Y + t*t*e.Y})
	}
}

// SVG-style endpoint arc
func (g *geomBuilder) arc(rx, ry, rot float64, large, sweep bool, e pt) {
	s := g.pos
	if rx == 0 || ry == 0 || (s == e) {
		g.line(e)
		return
	}
	rx, ry = math.Abs(rx), math.Abs(ry)
	phi := rot * math.Pi / 180
	cp, sp := math.Cos(phi), math.Sin(phi)
	dx, dy := (s.X-e.X)/2, (s.Y-e.Y)/2
	x1 := cp*dx + sp*dy
	y1 := -sp*dx + cp*dy
	lam := x1*x1/(rx*rx) + y1*y1/(ry*ry)
	if lam > 1 {
		k := math.Sqrt(lam)
		rx *= k
		ry *= k
	}
	num := rx*rx*ry*ry - rx*rx*y1*y1 - ry*ry*x1*x1
	den := rx*rx*y1*y1 + ry*ry*x1*x1
	co := 0.0
	if den != 0 && num > 0 {
		co = math.Sqrt(num / den)
	}
	if large == sweep {
		co = -co
	}
	cx1 := co * rx * y1 / ry
	cy1 := -co * ry * x1 / rx
	cx := cp*cx1 - sp*cy1 + (s.X+e.X)/2
	cy := sp*cx1 + cp*cy1 + (s.Y+e.Y)/2
	ang := func(ux, uy, vx, vy float64) float64 {
		a := math.Atan2(ux*vy-uy*vx, ux*vx+uy*vy)
		return a
	}
	t1 := ang(1, 0, (x1-cx1)/rx, (y1-cy1)/ry)
	dt := ang((x1-cx1)/rx, (y1-cy1)/ry, (-x1-cx1)/rx, (-y1-cy1)/ry)
	if !sweep && dt > 0 {
		dt -= 2 * math.Pi
	} else if sweep && dt < 0 {
		dt += 2 * math.Pi
	}
	n := int(math.Abs(dt) * math.Max(rx, ry) * xpsToPlot / 8)
	if n < 6 {
		n = 6
	}
	if n > 360 {
		n = 360
	}
	for i := 1; i <= n; i++ {
		t := t1 + dt*float64(i)/float64(n)
		x := rx * math.Cos(t)
		y := ry * math.Sin(t)
		g.line(pt{cp*x - sp*y + cx, sp*x + cp*y + cy})
	}
	g.pos = e
}

// abbreviated geometry syntax ("M 10,10 L 20,20 C ... Z")
func parseAbbrev(s string) []figure {
	var g geomBuilder
	toks := tokenize(s)
	i := 0
	cmd := byte(0)
	var lastCtrl pt
	lastWasCurve, lastWasQuad := false, false
	num := func() (float64, bool) {
		if i < len(toks) && !isCmd(toks[i]) {
			v, err := strconv.ParseFloat(toks[i], 64)
			i++
			return v, err == nil
		}
		return 0, false
	}
	pair := func() (pt, bool) {
		x, ok1 := num()
		y, ok2 := num()
		return pt{x, y}, ok1 && ok2
	}
	for i < len(toks) {
		if isCmd(toks[i]) {
			cmd = toks[i][0]
			i++
			if cmd == 'F' || cmd == 'f' {
				num()
				continue
			}
			if cmd == 'Z' || cmd == 'z' {
				g.close()
				lastWasCurve, lastWasQuad = false, false
				continue
			}
		} else if cmd == 0 {
			i++
			continue
		}
		rel := cmd >= 'a'
		base := pt{}
		if rel {
			base = g.pos
		}
		add := func(p pt) pt { return pt{p.X + base.X, p.Y + base.Y} }
		curve, quadc := false, false
		switch cmd {
		case 'M', 'm':
			p, ok := pair()
			if !ok {
				return g.figs
			}
			g.move(add(p))
			if cmd == 'M' {
				cmd = 'L'
			} else {
				cmd = 'l'
			}
		case 'L', 'l':
			p, ok := pair()
			if !ok {
				return g.figs
			}
			g.line(add(p))
		case 'H', 'h':
			v, ok := num()
			if !ok {
				return g.figs
			}
			if rel {
				v += g.pos.X
			}
			g.line(pt{v, g.pos.Y})
		case 'V', 'v':
			v, ok := num()
			if !ok {
				return g.figs
			}
			if rel {
				v += g.pos.Y
			}
			g.line(pt{g.pos.X, v})
		case 'C', 'c':
			c1, ok1 := pair()
			c2, ok2 := pair()
			e, ok3 := pair()
			if !(ok1 && ok2 && ok3) {
				return g.figs
			}
			c1, c2, e = add(c1), add(c2), add(e)
			g.cubic(c1, c2, e)
			lastCtrl, curve = c2, true
		case 'S', 's':
			c2, ok1 := pair()
			e, ok2 := pair()
			if !(ok1 && ok2) {
				return g.figs
			}
			c1 := g.pos
			if lastWasCurve {
				c1 = pt{2*g.pos.X - lastCtrl.X, 2*g.pos.Y - lastCtrl.Y}
			}
			c2, e = add(c2), add(e)
			g.cubic(c1, c2, e)
			lastCtrl, curve = c2, true
		case 'Q', 'q':
			c, ok1 := pair()
			e, ok2 := pair()
			if !(ok1 && ok2) {
				return g.figs
			}
			c, e = add(c), add(e)
			g.quad(c, e)
			lastCtrl, quadc = c, true
		case 'T', 't':
			e, ok := pair()
			if !ok {
				return g.figs
			}
			c := g.pos
			if lastWasQuad {
				c = pt{2*g.pos.X - lastCtrl.X, 2*g.pos.Y - lastCtrl.Y}
			}
			e = add(e)
			g.quad(c, e)
			lastCtrl, quadc = c, true
		case 'A', 'a':
			r, ok1 := pair()
			rot, ok2 := num()
			la, ok3 := num()
			sw, ok4 := num()
			e, ok5 := pair()
			if !(ok1 && ok2 && ok3 && ok4 && ok5) {
				return g.figs
			}
			g.arc(r.X, r.Y, rot, la != 0, sw != 0, add(e))
		default:
			i++
		}
		lastWasCurve, lastWasQuad = curve, quadc
	}
	return g.figs
}

func isCmd(t string) bool {
	return len(t) == 1 && strings.ContainsAny(t, "MmLlHhVvCcSsQqTtAaZzFf")
}

func tokenize(s string) []string {
	var out []string
	cur := strings.Builder{}
	flush := func() {
		if cur.Len() > 0 {
			out = append(out, cur.String())
			cur.Reset()
		}
	}
	for idx := 0; idx < len(s); idx++ {
		c := s[idx]
		switch {
		case c == ' ' || c == ',' || c == '\t' || c == '\n' || c == '\r':
			flush()
		case strings.IndexByte("MmLlHhVvCcSsQqTtAaZzFf", c) >= 0 && !(c == 'e' || c == 'E'):
			flush()
			out = append(out, string(c))
		case (c == '-' || c == '+') && cur.Len() > 0 && !strings.HasSuffix(strings.ToLower(cur.String()), "e"):
			flush()
			cur.WriteByte(c)
		case c == '.' && strings.Contains(cur.String(), ".") && !strings.ContainsAny(cur.String(), "eE"):
			flush()
			cur.WriteByte(c)
		default:
			cur.WriteByte(c)
		}
	}
	flush()
	return out
}

// ---------- XML walk ----------

type pageResult struct {
	w, h   float64
	polys  []poly // in plotter units, Y up
	glyphs int
}

type frame struct {
	name string
	m    mat
}

type pathState struct {
	m          mat
	data       string
	geoms      []figure
	fill       bool
	stroke     bool
	imageFill  bool
	inGeometry bool
	geomM      mat
	figure     *figure
}

func attr(se xml.StartElement, name string) (string, bool) {
	for _, a := range se.Attr {
		if a.Name.Local == name {
			return a.Value, true
		}
	}
	return "", false
}

func isTransparent(c string) bool {
	c = strings.TrimSpace(c)
	return c == "" || strings.HasPrefix(strings.ToUpper(c), "#00") && len(c) == 9
}

func parsePage(r io.Reader, resources map[string][]figure) (pageResult, error) {
	var res pageResult
	dec := xml.NewDecoder(r)
	dec.Strict = false
	stack := []frame{{"root", identity}}
	var ps *pathState
	var geomBuf geomBuilder
	inResDict := false
	resKey := ""

	top := func() mat { return stack[len(stack)-1].m }

	finishGeom := func(target *[]figure, figs []figure, m mat) {
		for _, f := range figs {
			nf := figure{closed: f.closed}
			for _, p := range f.pts {
				nf.pts = append(nf.pts, m.apply(p))
			}
			*target = append(*target, nf)
		}
	}

	for {
		tok, err := dec.Token()
		if err == io.EOF {
			break
		}
		if err != nil {
			return res, err
		}
		switch t := tok.(type) {
		case xml.StartElement:
			n := t.Name.Local
			m := top()
			switch {
			case n == "FixedPage":
				if v, ok := attr(t, "Width"); ok {
					res.w, _ = strconv.ParseFloat(v, 64)
				}
				if v, ok := attr(t, "Height"); ok {
					res.h, _ = strconv.ParseFloat(v, 64)
				}
			case n == "Canvas":
				if v, ok := attr(t, "RenderTransform"); ok {
					if tm, ok := parseMat(v); ok {
						m = mul(tm, m)
					}
				}
			case n == "ResourceDictionary":
				inResDict = true
			case n == "Path":
				ps = &pathState{m: m}
				if v, ok := attr(t, "RenderTransform"); ok {
					if tm, ok := parseMat(v); ok {
						ps.m = mul(tm, m)
					}
				}
				if v, ok := attr(t, "Data"); ok {
					ps.data = v
				}
				if v, ok := attr(t, "Fill"); ok && !isTransparent(v) {
					ps.fill = true
				}
				if v, ok := attr(t, "Stroke"); ok && !isTransparent(v) {
					ps.stroke = true
				}
			case n == "Glyphs":
				res.glyphs++
			case n == "MatrixTransform":
				if v, ok := attr(t, "Matrix"); ok {
					if tm, ok := parseMat(v); ok {
						parent := stack[len(stack)-1].name
						switch {
						case strings.HasSuffix(parent, "Canvas.RenderTransform"):
							// applies to the Canvas frame below this property element
							if len(stack) >= 2 {
								stack[len(stack)-2].m = mul(tm, stack[len(stack)-2].m)
							}
						case strings.HasSuffix(parent, "Path.RenderTransform") && ps != nil:
							ps.m = mul(tm, ps.m)
						case strings.HasSuffix(parent, "PathGeometry.Transform") && ps != nil:
							ps.geomM = mul(tm, ps.geomM)
						}
					}
				}
			case n == "ImageBrush" || n == "VisualBrush":
				if ps != nil {
					ps.imageFill = true
				}
			case n == "SolidColorBrush" || strings.HasSuffix(n, "GradientBrush"):
				if ps != nil {
					parent := stack[len(stack)-1].name
					if strings.HasSuffix(parent, "Path.Fill") {
						ps.fill = true
					} else if strings.HasSuffix(parent, "Path.Stroke") {
						ps.stroke = true
					}
				}
			case n == "PathGeometry":
				geomBuf = geomBuilder{}
				if ps != nil {
					ps.inGeometry = true
					ps.geomM = identity
					if v, ok := attr(t, "Transform"); ok {
						if tm, ok := parseMat(v); ok {
							ps.geomM = tm
						}
					}
				}
				if v, ok := attr(t, "Figures"); ok {
					geomBuf.figs = append(geomBuf.figs, parseAbbrev(v)...)
				}
				if inResDict {
					resKey, _ = attr(t, "Key")
				}
			case n == "PathFigure":
				if v, ok := attr(t, "StartPoint"); ok {
					f := splitNums(v)
					if len(f) == 2 {
						geomBuf.move(pt{f[0], f[1]})
					}
				}
				if v, ok := attr(t, "IsClosed"); ok && strings.EqualFold(v, "true") && geomBuf.cur != nil {
					geomBuf.cur.closed = true
				}
			case n == "PolyLineSegment":
				v, _ := attr(t, "Points")
				f := splitNums(v)
				for k := 0; k+1 < len(f); k += 2 {
					geomBuf.line(pt{f[k], f[k+1]})
				}
			case n == "PolyBezierSegment":
				v, _ := attr(t, "Points")
				f := splitNums(v)
				for k := 0; k+5 < len(f); k += 6 {
					geomBuf.cubic(pt{f[k], f[k+1]}, pt{f[k+2], f[k+3]}, pt{f[k+4], f[k+5]})
				}
			case n == "PolyQuadraticBezierSegment":
				v, _ := attr(t, "Points")
				f := splitNums(v)
				for k := 0; k+3 < len(f); k += 4 {
					geomBuf.quad(pt{f[k], f[k+1]}, pt{f[k+2], f[k+3]})
				}
			case n == "ArcSegment":
				pv, _ := attr(t, "Point")
				sv, _ := attr(t, "Size")
				rv, _ := attr(t, "RotationAngle")
				lv, _ := attr(t, "IsLargeArc")
				dv, _ := attr(t, "SweepDirection")
				p, s := splitNums(pv), splitNums(sv)
				rot, _ := strconv.ParseFloat(rv, 64)
				if len(p) == 2 && len(s) == 2 {
					geomBuf.arc(s[0], s[1], rot, strings.EqualFold(lv, "true"), strings.EqualFold(dv, "Clockwise"), pt{p[0], p[1]})
				}
			}
			stack = append(stack, frame{n, m})
		case xml.EndElement:
			n := t.Name.Local
			switch n {
			case "ResourceDictionary":
				inResDict = false
			case "PathFigure":
				if f := geomBuf.cur; f != nil {
					_ = f
				}
				geomBuf.end()
			case "PathGeometry":
				if inResDict && resKey != "" && ps == nil {
					resources[resKey] = geomBuf.figs
					resKey = ""
				} else if ps != nil {
					finishGeom(&ps.geoms, geomBuf.figs, ps.geomM)
					ps.inGeometry = false
				}
				geomBuf = geomBuilder{}
			case "Path":
				if ps != nil {
					var figs []figure
					if ps.data != "" {
						if strings.HasPrefix(ps.data, "{StaticResource") {
							key := strings.TrimSpace(strings.TrimSuffix(strings.TrimPrefix(ps.data, "{StaticResource"), "}"))
							figs = resources[key]
						} else {
							figs = parseAbbrev(ps.data)
						}
					}
					figs = append(figs, ps.geoms...)
					if (ps.fill || ps.stroke) && !ps.imageFill {
						for _, f := range figs {
							if len(f.pts) < 2 {
								continue
							}
							var pl poly
							for _, p := range f.pts {
								q := ps.m.apply(p)
								pl = append(pl, q)
							}
							if (ps.fill || f.closed) && pl[0] != pl[len(pl)-1] {
								pl = append(pl, pl[0])
							}
							res.polys = append(res.polys, pl)
						}
					}
				}
				ps = nil
			}
			if len(stack) > 1 {
				stack = stack[:len(stack)-1]
			}
		}
	}
	// to plotter units, Y up
	for i, pl := range res.polys {
		for j, p := range pl {
			pl[j] = pt{p.X * xpsToPlot, (res.h - p.Y) * xpsToPlot}
		}
		res.polys[i] = pl
	}
	return res, nil
}

var digitsRe = regexp.MustCompile(`\d+`)

func naturalLess(a, b string) bool {
	na, nb := digitsRe.FindAllString(a, -1), digitsRe.FindAllString(b, -1)
	for i := 0; i < len(na) && i < len(nb); i++ {
		x, _ := strconv.Atoi(na[i])
		y, _ := strconv.Atoi(nb[i])
		if x != y {
			return x < y
		}
	}
	return a < b
}

type cutJob struct {
	data   []byte
	cuts   int
	glyphs int
	pages  int
}

// xpsToCAMMGL converts a whole XPS job to one CAMM-GL stream.
// Pages are placed one after another along X, 10 mm apart.
func xpsToCAMMGL(b []byte) (cutJob, error) {
	var job cutJob
	zr, err := zip.NewReader(bytes.NewReader(b), int64(len(b)))
	if err != nil {
		return job, fmt.Errorf("not an XPS file: %v", err)
	}
	var pages []*zip.File
	var dicts []*zip.File
	for _, f := range zr.File {
		ln := strings.ToLower(f.Name)
		if strings.HasSuffix(ln, ".fpage") {
			pages = append(pages, f)
		} else if strings.HasSuffix(ln, ".dict") {
			dicts = append(dicts, f)
		}
	}
	sort.Slice(pages, func(i, j int) bool { return naturalLess(pages[i].Name, pages[j].Name) })
	resources := map[string][]figure{}
	for _, d := range dicts { // remote resource dictionaries
		rc, err := d.Open()
		if err == nil {
			parsePage(rc, resources)
			rc.Close()
		}
	}
	var sb strings.Builder
	sb.WriteString("IN;PA;")
	offsetX := 0.0
	for _, pf := range pages {
		rc, err := pf.Open()
		if err != nil {
			return job, err
		}
		pr, err := parsePage(rc, resources)
		rc.Close()
		if err != nil {
			return job, fmt.Errorf("page %s: %v", pf.Name, err)
		}
		job.pages++
		job.glyphs += pr.glyphs
		n, maxX := emitPolys(&sb, pr, offsetX)
		job.cuts += n
		if n > 0 {
			offsetX = maxX + 400 // 10 mm gap
		}
	}
	sb.WriteString("PU0,0;")
	job.data = []byte(sb.String())
	return job, nil
}

type pbox struct {
	pl                     poly
	minx, miny, maxx, maxy float64
}

func emitPolys(sb *strings.Builder, pr pageResult, offsetX float64) (int, float64) {
	pw, ph := pr.w*xpsToPlot, pr.h*xpsToPlot
	var boxes []pbox
	for _, pl := range pr.polys {
		b := pbox{pl: pl, minx: math.Inf(1), miny: math.Inf(1), maxx: math.Inf(-1), maxy: math.Inf(-1)}
		for _, p := range pl {
			b.minx, b.miny = math.Min(b.minx, p.X), math.Min(b.miny, p.Y)
			b.maxx, b.maxy = math.Max(b.maxx, p.X), math.Max(b.maxy, p.Y)
		}
		// skip page-sized frames (white backgrounds, page borders)
		if len(pl) <= 6 && pw > 0 && b.maxx-b.minx >= pw*0.98 && b.maxy-b.miny >= ph*0.98 {
			continue
		}
		boxes = append(boxes, b)
	}
	if len(boxes) == 0 {
		return 0, offsetX
	}
	minx, miny, maxx := math.Inf(1), math.Inf(1), math.Inf(-1)
	for _, b := range boxes {
		minx, miny, maxx = math.Min(minx, b.minx), math.Min(miny, b.miny), math.Max(maxx, b.maxx)
	}
	sort.SliceStable(boxes, func(i, j int) bool {
		return (boxes[i].maxx-boxes[i].minx)*(boxes[i].maxy-boxes[i].miny) <
			(boxes[j].maxx-boxes[j].minx)*(boxes[j].maxy-boxes[j].miny)
	})
	conv := func(p pt) (int, int) {
		return int(math.Round(p.X - minx + offsetX)), int(math.Round(p.Y - miny))
	}
	for _, b := range boxes {
		x, y := conv(b.pl[0])
		fmt.Fprintf(sb, "PU%d,%d;", x, y)
		lx, ly := x, y
		n := 0
		for _, p := range b.pl[1:] {
			x, y := conv(p)
			if x == lx && y == ly {
				continue
			}
			if n%100 == 0 {
				if n > 0 {
					sb.WriteString(";")
				}
				sb.WriteString("PD")
			} else {
				sb.WriteString(",")
			}
			fmt.Fprintf(sb, "%d,%d", x, y)
			lx, ly = x, y
			n++
		}
		if n > 0 {
			sb.WriteString(";")
		}
	}
	return len(boxes), maxx - minx + offsetX
}
