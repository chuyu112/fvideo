import Foundation
import ImageIO
import SwiftUI

struct ProductLibrary: Sendable {
    struct Product: Identifiable, Sendable {
        let id: String
        let title: String
        let url: URL
        let searchText: String
    }

    private struct Manifest: Decodable {
        struct Entry: Decodable {
            let id: String
            let title: String
            let file: String
        }
        let total: Int
        let images: [Entry]
    }

    let products: [Product]
    let total: Int

    static func load(root: URL) throws -> Self {
        let base = root.appendingPathComponent("assets_library/product_showcase_reference_200", isDirectory: true)
        let manifest = try JSONDecoder().decode(Manifest.self, from: Data(contentsOf: base.appendingPathComponent("index.json")))
        let files = Set(try FileManager.default.contentsOfDirectory(atPath: base.path))
        var seen = Set<String>()
        let products = manifest.images.compactMap { row -> Product? in
            guard files.contains(row.file), row.file.lowercased().hasSuffix(".png"),
                  seen.insert(row.id).inserted else { return nil }
            let url = base.appendingPathComponent(row.file)
            guard let info = try? url.resourceValues(forKeys: [.isRegularFileKey, .fileSizeKey]),
                  info.isRegularFile == true, (info.fileSize ?? 0) > 0 else { return nil }
            return Product(id: row.id, title: row.title, url: url, searchText: row.id + " " + row.title)
        }
        return Self(products: products, total: manifest.total)
    }

    func matching(_ query: String) -> [Product] {
        let simplified = query.applyingTransform(StringTransform("Traditional-Simplified"), reverse: false) ?? query
        let words = simplified.split(whereSeparator: \.isWhitespace).map(String.init)
        if words.isEmpty { return products }
        return products.filter { product in
            words.allSatisfy { product.searchText.localizedCaseInsensitiveContains($0) }
        }
    }
}

// Decode only visible thumbnails. Serial decoding bounds peak memory while scrolling.
private actor ProductThumbnails {
    static let shared = ProductThumbnails()
    private let cache = NSCache<NSURL, CGImage>()

    init() {
        cache.totalCostLimit = 48 * 1024 * 1024
    }

    func load(_ url: URL, preview: Bool) -> CGImage? {
        guard !Task.isCancelled else { return nil }
        if !preview, let hit = cache.object(forKey: url as NSURL) { return hit }
        return autoreleasepool {
            let options: [CFString: Any] = [
                kCGImageSourceCreateThumbnailFromImageAlways: true,
                kCGImageSourceCreateThumbnailWithTransform: true,
                kCGImageSourceThumbnailMaxPixelSize: preview ? 2400 : 420,
                kCGImageSourceShouldCacheImmediately: true
            ]
            guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
                  let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary) else { return nil }
            if !preview { cache.setObject(image, forKey: url as NSURL, cost: image.bytesPerRow * image.height) }
            return image
        }
    }
}

private struct ProductPhoto: View {
    let item: ProductLibrary.Product
    var preview = false
    @State private var image: CGImage?
    @State private var failed = false

    var body: some View {
        Color(nsColor: .underPageBackgroundColor)
            .aspectRatio(4.0 / 3.0, contentMode: .fit)
            .overlay {
                if let image {
                    Image(decorative: image, scale: 1).resizable().scaledToFit()
                } else if failed {
                    Label("无法读取图片", systemImage: "exclamationmark.triangle").font(.caption)
                } else {
                    ProgressView().controlSize(.small)
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: 8))
            .task(id: item.url) {
                image = nil
                failed = false
                let next = await ProductThumbnails.shared.load(item.url, preview: preview)
                guard !Task.isCancelled else { return }
                image = next
                failed = next == nil
            }
            .onDisappear { image = nil }
    }
}

struct ProductGalleryLauncher: View {
    let root: URL
    @State private var library: ProductLibrary?
    @State private var failed = false
    @State private var presented = false

    private func refresh() async {
        let directory = root
        let fresh = await Task.detached(priority: .userInitiated) { try? ProductLibrary.load(root: directory) }.value
        guard !Task.isCancelled else { return }
        library = fresh
        failed = fresh == nil
    }

    var body: some View {
        HStack {
            Label("货品图库", systemImage: "photo.on.rectangle").font(.subheadline.bold())
            if let library {
                Text(library.products.count == library.total ? "\(library.total) 张" : "\(library.products.count) / \(library.total) 张")
                    .font(.caption.monospacedDigit())
                    .foregroundColor(library.products.count == library.total ? .secondary : .orange)
            } else if failed {
                Text("未读取到图库").font(.caption).foregroundColor(.orange)
            } else {
                ProgressView().controlSize(.small)
            }
            Spacer()
            Button("查看图库") { presented = true }.buttonStyle(.link)
        }
        .task(id: root) { await refresh() }
        .sheet(isPresented: $presented) {
            ProductGallery(library: library, refresh: refresh)
                .task { await refresh() }
        }
    }
}

private struct ProductGallery: View {
    let library: ProductLibrary?
    let refresh: () async -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var search = ""
    @State private var selection: Int?

    var body: some View {
        let items = library?.matching(search) ?? []
        VStack(spacing: 14) {
            HStack(spacing: 12) {
                Text("货品图库").font(.title2.bold())
                if let library {
                    Text("\(items.count) / \(library.total) 张").font(.callout.monospacedDigit()).foregroundStyle(.secondary)
                }
                Spacer()
                if selection == nil {
                    TextField("搜索款式、颜色或编号", text: $search).frame(width: 230)
                    Button { Task { await refresh() } } label: { Image(systemName: "arrow.clockwise") }
                        .help("重新读取货品图库")
                }
                Button("完成") { dismiss() }.keyboardShortcut(.defaultAction)
            }
            if let index = selection, items.indices.contains(index) {
                let item = items[index]
                ProductPhoto(item: item, preview: true).frame(maxWidth: .infinity, maxHeight: .infinity)
                HStack {
                    Button("返回图库") { selection = nil }.keyboardShortcut(.cancelAction)
                    Text(item.id).monospacedDigit().foregroundStyle(.secondary)
                    Text(item.title).lineLimit(1).help(item.title)
                    Spacer()
                    Button { selection = index - 1 } label: { Image(systemName: "chevron.left") }
                        .disabled(index == 0).keyboardShortcut(.leftArrow, modifiers: []).help("上一张")
                    Text("\(index + 1) / \(items.count)").monospacedDigit()
                    Button { selection = index + 1 } label: { Image(systemName: "chevron.right") }
                        .disabled(index + 1 == items.count).keyboardShortcut(.rightArrow, modifiers: []).help("下一张")
                }
            } else if items.isEmpty {
                Spacer()
                if library == nil || library?.products.isEmpty == true {
                    Label("图库未就绪，请检查货品图片及 index.json 后刷新。", systemImage: "photo")
                } else {
                    Text("没有匹配的货品").foregroundStyle(.secondary)
                    Button("清空搜索") { search = "" }
                }
                Spacer()
            } else {
                ScrollViewReader { proxy in
                    ScrollView {
                        LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 14), count: 4), spacing: 18) {
                            ForEach(items.indices, id: \.self) { index in
                                let item = items[index]
                                Button { selection = index } label: {
                                    VStack(alignment: .leading, spacing: 5) {
                                        ProductPhoto(item: item)
                                        Text(item.title).lineLimit(1).font(.callout)
                                        Text(item.id).font(.caption.monospaced()).foregroundStyle(.secondary)
                                    }
                                    .contentShape(Rectangle())
                                }
                                .buttonStyle(.plain)
                                .help(item.title)
                                .id(item.id)
                            }
                        }.padding(.trailing, 6)
                    }
                    .onChange(of: search) { _ in
                        if let first = items.first { proxy.scrollTo(first.id, anchor: .top) }
                    }
                }
            }
        }
        .padding(20)
        .frame(width: 840, height: 610)
    }
}
