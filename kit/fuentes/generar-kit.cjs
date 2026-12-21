const fs = require("node:fs/promises");
const path = require("node:path");
const { execFileSync } = require("node:child_process");
const assert = require("node:assert/strict");
const globalRoot = execFileSync(process.env.ComSpec || "cmd.exe", ["/d", "/s", "/c", "npm root -g"], { encoding: "utf8" }).trim();
const {
  Document, Packer, Paragraph, TextRun, HeadingLevel, Header, Footer,
  AlignmentType, PageNumber,
} = require(require.resolve("docx", { paths: [__dirname, globalRoot] }));
const documents = require("./documentos.json");

const root = path.resolve(__dirname, "..");
const warning = "DEMOSTRACIÓN | CONTENIDO 100 % SINTÉTICO | NO ES POLÍTICA DE NINGUNA ENTIDAD";

function paragraph(text) {
  return new Paragraph({
    spacing: { after: 140 },
    children: [new TextRun(text)],
  });
}

async function main() {
  assert.equal(documents.length, 8);
  assert.equal(new Set(documents.map((item) => item.file)).size, 8);
  const manifest = [];
  for (const item of documents) {
    assert.ok(item.sections.length >= 3, item.file);
    const children = [
      new Paragraph({ heading: HeadingLevel.TITLE, children: [new TextRun(item.title)] }),
      paragraph(warning),
      paragraph(`Código: ${item.code} | Versión: ${item.version} | Estado: ${item.status}`),
      paragraph(`Fecha: ${item.date} | Propietario ficticio: ${item.owner}`),
      paragraph("Entidad ficticia del escenario: Banco Horizonte Demo. Ningún contenido describe a una entidad real."),
    ];
    for (const section of item.sections) {
      children.push(new Paragraph({
        heading: HeadingLevel.HEADING_1,
        children: [new TextRun(section.title)],
      }));
      children.push(...section.paragraphs.map(paragraph));
    }
    children.push(paragraph("Fin del documento. Material didáctico; no utilizar para operaciones, decisiones financieras ni cumplimiento normativo reales."));
    const doc = new Document({
      creator: "Demo Work IQ A2A - contenido sintético",
      title: item.title,
      description: warning,
      styles: {
        default: { document: { run: { font: "Arial", size: 22 } } },
        paragraphStyles: [
          { id: "Title", name: "Title", basedOn: "Normal",
            run: { font: "Arial", size: 38, bold: true, color: "17365D" },
            paragraph: { spacing: { after: 240 } } },
          { id: "Heading1", name: "Heading 1", basedOn: "Normal", next: "Normal", quickFormat: true,
            run: { font: "Arial", size: 27, bold: true, color: "17365D" },
            paragraph: { outlineLevel: 0, spacing: { before: 220, after: 120 } } },
        ],
      },
      sections: [{
        properties: {
          page: {
            size: { width: 11906, height: 16838 },
            margin: { top: 1134, right: 1134, bottom: 1134, left: 1134 },
          },
        },
        headers: { default: new Header({ children: [paragraph("Banco Horizonte Demo | Material sintético")] }) },
        footers: { default: new Footer({ children: [new Paragraph({
          alignment: AlignmentType.CENTER,
          children: [
            new TextRun("Solo demostración | Página "),
            new TextRun({ children: [PageNumber.CURRENT] }),
          ],
        })] }) },
        children,
      }],
    });
    const destination = path.join(root, "documentos", item.library, item.file);
    await fs.mkdir(path.dirname(destination), { recursive: true });
    const buffer = await Packer.toBuffer(doc);
    await fs.writeFile(destination, buffer);
    manifest.push({
      file: path.relative(root, destination).replaceAll("\\", "/"),
      code: item.code,
      version: item.version,
      status: item.status,
      bytes: buffer.length,
      paragraphs: item.sections.reduce((sum, section) => sum + section.paragraphs.length, 0),
    });
    console.log(`OK ${item.file}: ${buffer.length} bytes`);
  }
  await fs.writeFile(path.join(root, "fuentes", "manifiesto.json"), JSON.stringify(manifest, null, 2) + "\n");
  console.log(`Generados ${manifest.length} documentos sintéticos.`);
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
