import Foundation
import Vision
import CoreImage
import AppKit

let args = CommandLine.arguments
guard args.count == 3 else {
    fputs("usage: foreground_mask.swift <input image> <output prefix>\n", stderr)
    exit(64)
}
let inputURL = URL(fileURLWithPath: args[1])
let outputPrefix = args[2]
let handler = VNImageRequestHandler(url: inputURL, options: [:])
let request = VNGenerateForegroundInstanceMaskRequest()
do {
    try handler.perform([request])
    guard let observation = request.results?.first else {
        fputs("no foreground result\n", stderr)
        exit(2)
    }
    print("instances:", observation.allInstances.map(String.init).joined(separator: ","))
    let context = CIContext(options: [.workingColorSpace: NSNull()])
    let colorSpace = CGColorSpace(name: CGColorSpace.linearGray)!
    for idx in observation.allInstances {
        let maskBuffer = try observation.generateScaledMaskForImage(forInstances: IndexSet(integer: idx), from: handler)
        let ci = CIImage(cvPixelBuffer: maskBuffer)
        let url = URL(fileURLWithPath: "\(outputPrefix)-instance-\(idx).png")
        let rect = ci.extent.integral
        try context.writePNGRepresentation(of: ci, to: url, format: .L8, colorSpace: colorSpace, options: [:])
        print("wrote", url.path, rect)
    }
    let all = try observation.generateScaledMaskForImage(forInstances: observation.allInstances, from: handler)
    let ci = CIImage(cvPixelBuffer: all)
    let url = URL(fileURLWithPath: "\(outputPrefix)-all.png")
    try context.writePNGRepresentation(of: ci, to: url, format: .L8, colorSpace: colorSpace, options: [:])
    print("wrote", url.path)
} catch {
    fputs("error: \(error)\n", stderr)
    exit(1)
}
