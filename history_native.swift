import Foundation
import NaturalLanguage
import Vision

let input = FileHandle.standardInput.readDataToEndOfFile()
if CommandLine.arguments.last == "ocr" {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["zh-Hans", "zh-Hant", "en-US"]
    request.usesLanguageCorrection = false
    try VNImageRequestHandler(data: input, options: [:]).perform([request])
    print((request.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n"))
} else {
    let texts = try JSONDecoder().decode([String].self, from: input)
    let lang: NLLanguage = CommandLine.arguments.last == "zh" ? .simplifiedChinese : .english
    guard let model = NLEmbedding.sentenceEmbedding(for: lang) else { exit(2) }
    let output = texts.map { model.vector(for: $0) ?? [] }
    FileHandle.standardOutput.write(try JSONEncoder().encode(output))
}
