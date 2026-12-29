import ifcopenshell,ifcopenshell.geom as G,numpy as np,trimesh,json,base64,re
import ifcopenshell.util.element as ue
m=ifcopenshell.open("docs/ifc/station-with-submarine-docked.ifc");st=G.settings();from ondine import services as sv;MERGE={};st.set("use-world-coords",True);st.set("mesher-linear-deflection",.03);st.set("mesher-angular-deflection",.45)
inner=lambda e:ue.get_psets(e).get("Massing_Subsea",{}).get("Group") in sv.MEP and re.match(r'(S\d|Hub|R\d|D\d)[AB]? ',e.Name)
fine=[e for e in m.by_type("IfcElement")+m.by_type("IfcSpace") if e.is_a("IfcSpace") or not inner(e)];rough=[e for e in m.by_type("IfcElement") if inner(e) and not(e.is_a("IfcFlowFitting") and not e.is_a("IfcDuctFitting"))]
s2=G.settings();s2.set("use-world-coords",True);s2.set("mesher-linear-deflection",.2);s2.set("mesher-angular-deflection",1.05);i2=G.iterator(s2,m,4,include=rough);i2.initialize()
while True:
    s=i2.get();e=m.by_guid(s.guid);p=ue.get_psets(e)["Massing_Subsea"];MERGE.setdefault((int(ue.get_container(e).Name=="Submarine deck"),re.match(r'S\d|Hub|R\d|D\d',e.Name)[0],p["Group"]),[]).append((np.array(s.geometry.verts).reshape(-1,3),np.array(s.geometry.faces).reshape(-1,3),p,e))
    if not i2.next():break
it=G.iterator(st,m,4,include=fine);it.initialize();E=[];vb=[];ib=[];nv=ni=0;tot=0
S=200.
while True:
    s=it.get();e=m.by_guid(s.guid);v=np.array(s.geometry.verts).reshape(-1,3);f=np.array(s.geometry.faces).reshape(-1,3);c=ue.get_container(e) or ue.get_aggregate(e)
    sub=c.Name=="Submarine deck";p=ue.get_psets(e).get("Massing_Subsea",{})
    if e.is_a("IfcGeographicElement"): pass
    elif e.is_a("IfcSpace"):
        b=v.min(0)/2+v.max(0)/2;E.append(dict(n=e.Name,k="room",sub=int(sub),at=b.round(2).tolist(),lvl=c.Name,a=ue.get_psets(e)["Qto_SpaceBaseQuantities"]["NetFloorArea"]))
    else:
        t=trimesh.Trimesh(v,f,process=True);t.merge_vertices(digits_vertex=4);t.update_faces(t.nondegenerate_faces())
        t=trimesh.graph.smooth_shade(t,angle=.62);v=np.round(np.asarray(t.vertices)*S).astype(np.int16);f=np.asarray(t.faces).astype(np.uint16);assert len(v)<65535
        vb.append(v.tobytes());ib.append(f.tobytes())
        E.append(dict(n=e.Name,g=e.GlobalId,c=e.is_a(),k=p.get("Group"),ph=p.get("Phase"),sub=int(sub),d=e.Description or "",y=p.get("System",""),p={a:b for a,b in p.items() if a not in("Group","Phase","System","id")},v=[nv,len(v)],i=[ni,f.size]));nv+=len(v);ni+=f.size
    if not it.next():break
NAME=dict(air='supply air',ret='return air',cw='cold water',hw='hot water',waste='drains and waste',mist='water mist',alarm='fire alarm and air sensors',ea='power A',eb='power B',lamp='lights',fixture='sinks, toilets and showers',ahu='air handler',chw='cooling water',o2='oxygen')
for (sub,own,g),L in MERGE.items():          # one mesh per sphere and system keeps the page quick on a phone
    t=trimesh.util.concatenate([trimesh.Trimesh(v,f,process=False) for v,f,*_ in L]);v=np.round(np.asarray(t.vertices)*S).astype(np.int16);f=np.asarray(t.faces).astype(np.uint16);assert len(v)<65535
    vb.append(v.tobytes());ib.append(f.tobytes());E.append(dict(n=f"{own} {NAME[g]}",c=f"{len(L)} IFC parts",k=g,ph=min(x[2]['Phase'] for x in L),sub=sub,d="Open the model page to pick single parts",y="",p={},v=[nv,len(v)],i=[ni,f.size]));nv+=len(v);ni+=f.size
json.dump(dict(scale=S,el=E,V=base64.b64encode(b"".join(vb)).decode(),I=base64.b64encode(b"".join(ib)).decode()),open("docs/model.json","w"),separators=(",",":"))
import os;print(len(E),nv,ni//3,os.path.getsize("docs/model.json"))
