// Cuts the car out of a photo and saves it as a PNG with a transparent background, cropped to the car.
// Uses Apple's Vision framework (macOS 14 or newer), so nothing has to be downloaded.
//
// Run: swift scripts/cutout.swift <photo.jpg> <out.png>

import AppKit
import CoreImage
import Vision

let args = CommandLine.arguments
guard args.count == 3, let image = CIImage(contentsOf: URL(fileURLWithPath: args[1])) else {
    print("usage: swift cutout.swift <photo> <out.png>")
    exit(1)
}

let request = VNGenerateForegroundInstanceMaskRequest()
let handler = VNImageRequestHandler(ciImage: image)
try handler.perform([request])
guard let result = request.results?.first else {
    print("no foreground found")
    exit(2)
}

// Keep only the largest object: the car, not people or bollards next to it
var largest = result.allInstances.first!
var largestArea = 0
for instance in result.allInstances {
    let mask = try result.generateScaledMaskForImage(forInstances: [instance], from: handler)
    let w = CVPixelBufferGetWidth(mask), h = CVPixelBufferGetHeight(mask)
    CVPixelBufferLockBaseAddress(mask, .readOnly)
    let base = CVPixelBufferGetBaseAddress(mask)!.assumingMemoryBound(to: Float32.self)
    let stride = CVPixelBufferGetBytesPerRow(mask) / 4
    var area = 0
    for y in Swift.stride(from: 0, to: h, by: 4) {
        for x in Swift.stride(from: 0, to: w, by: 4) where base[y * stride + x] > 0.5 { area += 1 }
    }
    CVPixelBufferUnlockBaseAddress(mask, .readOnly)
    if area > largestArea { largestArea = area; largest = instance }
}

let cut = try result.generateMaskedImage(ofInstances: [largest], from: handler, croppedToInstancesExtent: true)
let ci = CIImage(cvPixelBuffer: cut)
let ctx = CIContext()
guard let cg = ctx.createCGImage(ci, from: ci.extent) else { exit(3) }
let rep = NSBitmapImageRep(cgImage: cg)
try rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: args[2]))
print("saved \(args[2]) \(cg.width)x\(cg.height)")
