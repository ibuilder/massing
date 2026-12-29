import ifcopenshell,ifcopenshell.geom as G,numpy as np,trimesh,json,base64,re
import ifcopenshell.util.element as ue
m=ifcopenshell.open("docs/ifc/station-with-submarine-docked.ifc");st=G.settings();st.set("use-world-coords",True);st.set("mesher-linear-deflection",.03);st.set("mesher-angular-deflection",.45)
it=G.iterator(st,m,4);it.initialize();E=[];vb=[];ib=[];nv=ni=0;tot=0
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
json.dump(dict(scale=S,el=E,V=base64.b64encode(b"".join(vb)).decode(),I=base64.b64encode(b"".join(ib)).decode()),open("docs/model.json","w"),separators=(",",":"))
import os;print(len(E),nv,ni//3,os.path.getsize("docs/model.json"))
