import AppKit
import SceneKit
import Metal

// Original local geometry, no third-party models/textures or brand replicas.
let cwd = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
let action = CommandLine.arguments[2]
func color(_ r: CGFloat,_ g: CGFloat,_ b: CGFloat) -> NSColor { NSColor(calibratedRed:r,green:g,blue:b,alpha:1) }
func mat(_ c:NSColor, _ metallic:CGFloat=0, _ rough:CGFloat=0.44) -> SCNMaterial {
 let m=SCNMaterial(); m.lightingModel = .physicallyBased; m.diffuse.contents=c; m.metalness.contents=metallic; m.roughness.contents=rough; return m
}
let graphite=mat(color(0.11,0.16,0.22),0.55,0.28), silver=mat(color(0.58,0.68,0.78),0.68,0.32), rubber=mat(color(0.055,0.075,0.10),0.08,0.65), ice=mat(color(0.73,0.81,0.90),0.0,0.52), teal=mat(color(0.12,0.52,0.49),0.22,0.28), blue=mat(color(0.13,0.36,0.78),0.18,0.37)
func box(_ name:String,_ w:CGFloat,_ h:CGFloat,_ d:CGFloat,_ rad:CGFloat,_ x:Float,_ y:Float,_ z:Float,_ m:SCNMaterial, _ parent:SCNNode) -> SCNNode {
 let g=SCNBox(width:w,height:h,length:d,chamferRadius:rad); g.firstMaterial=m; let n=SCNNode(geometry:g); n.name=name; n.position=SCNVector3(x,y,z); parent.addChildNode(n); return n
}
func cylinder(_ name:String,_ radius:CGFloat,_ height:CGFloat,_ x:Float,_ y:Float,_ z:Float,_ m:SCNMaterial,_ parent:SCNNode)->SCNNode {
 let g=SCNCylinder(radius:radius,height:height);g.radialSegmentCount=96;g.firstMaterial=m;let n=SCNNode(geometry:g);n.name=name;n.position=SCNVector3(x,y,z);parent.addChildNode(n);return n
}
func screen(_ name:String,_ w:CGFloat,_ h:CGFloat,_ x:Float,_ y:Float,_ z:Float,_ file:String,_ parent:SCNNode){
 let pl=SCNPlane(width:w,height:h);let m=SCNMaterial(); m.lightingModel = .constant;m.diffuse.contents=NSImage(contentsOf:cwd.appendingPathComponent(file))!;m.diffuse.mipFilter = .linear;m.diffuse.minificationFilter = .linear;m.diffuse.magnificationFilter = .linear;pl.firstMaterial=m;let s=SCNNode(geometry:pl);s.name=name;s.position=SCNVector3(x,y,z);parent.addChildNode(s)
}
func light(_ scene:SCNScene,_ type:SCNLight.LightType,_ intensity:CGFloat,_ loc:SCNVector3,_ target:SCNVector3,_ c:NSColor,_ shadow:Bool=false){
 let n=SCNNode(); let l=SCNLight();l.type=type;l.intensity=intensity;l.color=c;l.castsShadow=shadow
 if shadow {l.shadowMode = .deferred;l.shadowMapSize=CGSize(width:2048,height:2048);l.shadowRadius=5;l.shadowSampleCount=24;l.shadowColor=color(0.04,0.08,0.14).withAlphaComponent(0.65)}
 if type == .spot {l.spotInnerAngle=48;l.spotOuterAngle=100;l.attenuationStartDistance=2;l.attenuationEndDistance=30}
 n.light=l;n.position=loc;scene.rootNode.addChildNode(n);if type != .ambient {n.look(at:target)}
}
func setup()->SCNScene{
 let scene=SCNScene();scene.background.contents=color(0.13,0.21,0.33)
 let floor=SCNFloor();floor.reflectivity=0.13;floor.reflectionFalloffEnd=11;floor.firstMaterial=mat(color(0.22,0.32,0.45),0.0,0.48);scene.rootNode.addChildNode(SCNNode(geometry:floor))
 light(scene,.ambient,420,SCNVector3(0,0,0),SCNVector3(0,0,0),color(0.71,0.82,1))
 light(scene,.directional,1100,SCNVector3(-4,7,5),SCNVector3(0,1,0),color(0.92,0.96,1),true)
 light(scene,.directional,760,SCNVector3(5,4,-4),SCNVector3(0,1,0),color(0.45,0.68,1))
 light(scene,.directional,340,SCNVector3(4,2,7),SCNVector3(0,1,0),color(0.82,0.92,1))
 return scene
}
func render(_ scene:SCNScene,_ eye:SCNVector3,_ point:SCNVector3,_ scale:Double,_ size:CGSize,_ name:String){
 let camera=SCNNode(); camera.camera=SCNCamera();camera.camera!.usesOrthographicProjection=true;camera.camera!.orthographicScale=scale;camera.camera!.zNear=0.1;camera.camera!.zFar=80;camera.camera!.wantsHDR=true; camera.camera!.exposureOffset=0;camera.camera!.wantsExposureAdaptation=false;camera.camera!.usesScreenSpaceAmbientOcclusion=true;camera.camera!.screenSpaceAmbientOcclusionIntensity=1.5
 camera.position=eye;scene.rootNode.addChildNode(camera);camera.look(at:point)
 guard let device=MTLCreateSystemDefaultDevice() else {fatalError("No Metal device")};let r=SCNRenderer(device:device,options:nil);r.scene=scene;r.pointOfView=camera;r.autoenablesDefaultLighting=false
 let im=r.snapshot(atTime:0,with:size,antialiasingMode:.multisampling4X);guard let t=im.tiffRepresentation,let b=NSBitmapImageRep(data:t),let data=b.representation(using:.png,properties:[:]) else {fatalError("PNG failure")};try! data.write(to:cwd.appendingPathComponent(name),options:.withoutOverwriting);print("rendered \(name) \(b.pixelsWide)x\(b.pixelsHigh)")
}
func objects(_ scene:SCNScene,_ moved:Bool,_ origin:SCNNode){
 _=box("blue block",0.75,0.75,0.75,0.025,moved ? -0.88 : 0.42,0.46,0.1,blue,origin)
 _=cylinder("teal cylinder",0.52,0.89,moved ? 0.38 : -0.63,0.46,-0.06,teal,origin)
}
if action == "frames" {
 for i in 0...1 {let s=setup();let stage=SCNNode();s.rootNode.addChildNode(stage);_ = box("test tabletop",3.2,0.11,2.4,0.03,0,0.055,0,ice,stage);stage.position.y=0.11;objects(s,i==1,stage);render(s,SCNVector3(2.7,3.1,7),SCNVector3(0,0.55,0),3.2,CGSize(width:640,height:440),"帧\(i+1).png")}
} else if action == "scenes" {
 let a=setup();let root=a.rootNode
 let monitor=SCNNode();root.addChildNode(monitor);monitor.eulerAngles.y = -0.05
 _=box("monitor rear case",5.28,3.03,0.24,0.085,0,2.18,0,graphite,monitor)
 _=box("screen bezel",5.13,2.87,0.06,0.043,0,2.18,0.14,rubber,monitor)
 screen("illustrative output review",4.96,2.70,0,2.18,0.173,"01-screen.png",monitor)
 _=box("monitor stand",0.38,0.68,0.34,0.05,0,0.46,-0.09,silver,monitor)
 _=box("monitor foot",1.68,0.12,1.02,0.1,0,0.08,0.16,silver,monitor)
 _=box("keyboard chassis",2.68,0.115,0.83,0.04,0,0.08,1.28,silver,root)
 for row in 0..<5 {for col in 0..<14 {_ = box("key",0.165,0.035,0.13,0.019,Float(col-7)*0.18+0.09,0.156,1.28+Float(row-2)*0.148,rubber,root)}}
 _=box("mouse",0.40,0.20,0.69,0.13,1.89,0.10,1.25,graphite,root)
 render(a,SCNVector3(1.4,3.7,11),SCNVector3(0,2.55,0),5.36,CGSize(width:1800,height:766),"01-业务核验-写实场景.png")
 let b=setup();let r=b.rootNode;let tablet=SCNNode();tablet.position=SCNVector3(-0.23,0.15,-0.35);tablet.eulerAngles=SCNVector3(-0.08,0.13,0);r.addChildNode(tablet)
 _=box("tablet housing",4.55,2.76,0.18,0.10,0,1.75,0,graphite,tablet)
 _=box("tablet back support",0.37,1.02,0.38,0.04,0,0.48,-0.16,silver,tablet)
 _=box("tablet foot",1.32,0.11,0.92,0.07,0,0.06,0.02,silver,tablet)
 _=box("tablet face",4.43,2.64,0.04,0.06,0,1.75,0.11,rubber,tablet)
 screen("illustrative continuous observation screen",4.18,2.36,0,1.75,0.136,"02-screen.png",tablet)
 let stand=SCNNode();stand.position=SCNVector3(1.45,0,1.29);r.addChildNode(stand)
 _=box("observation plinth",1.7,0.14,1.30,0.06,0,0.07,0,ice,stand)
 _=cylinder("observed cylinder",0.31,0.63,0.38,0.445,0,teal,stand)
 _=box("observed block",0.49,0.49,0.49,0.025,-0.37,0.385,0.02,blue,stand)
 // A generic speaker, not a brand or product model: cylinder on the table, aligned perforated cap.
 let s=cylinder("speaker housing",0.37,0.67,-2.04,0.335,0.79,graphite,r)
 _=cylinder("speaker top",0.34,0.045,-2.04,0.69,0.79,rubber,r)
 _=cylinder("speaker teal indicator",0.19,0.025,-2.04,0.723,0.79,teal,r)
 render(b,SCNVector3(-1.2,3.68,10.5),SCNVector3(0,2.24,0.25),5.32,CGSize(width:1800,height:766),"02-持续观察-写实场景.png")
}
