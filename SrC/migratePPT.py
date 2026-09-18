from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.oxml.ns import qn
from copy import deepcopy

from toolboxLogger import get_logger


logger = get_logger("migrate_ppt")
from io import BytesIO
import os


def _get_layout_by_name(prs, name):
    for layout in prs.slide_layouts:
        if layout.name == name:
            return layout
    return prs.slide_layouts[0]


def _remove_all_slides(prs):
    """Remove all existing slides from a presentation via XML."""
    slide_id_list = prs.slides._sldIdLst
    for slide_id in list(slide_id_list):
        prs.part.drop_rel(slide_id.rId)
        slide_id_list.remove(slide_id)


def _fill_placeholder_text(source_shape, target_shape):
    """Copy text from source placeholder to target placeholder."""
    if not source_shape.has_text_frame or not target_shape.has_text_frame:
        return
    src_tf = source_shape.text_frame
    tgt_tf = target_shape.text_frame

    tgt_tf.word_wrap = src_tf.word_wrap
    tgt_tf.margin_left = src_tf.margin_left
    tgt_tf.margin_right = src_tf.margin_right
    tgt_tf.margin_top = src_tf.margin_top
    tgt_tf.margin_bottom = src_tf.margin_bottom
    tgt_tf.vertical_anchor = src_tf.vertical_anchor

    tgt_tf.clear()

    for i, src_para in enumerate(src_tf.paragraphs):
        tgt_para = tgt_tf.paragraphs[0] if i == 0 else tgt_tf.add_paragraph()
        _copy_paragraph(src_para, tgt_para)


def _copy_font(source_font, target_font):
    target_font.bold = source_font.bold
    target_font.italic = source_font.italic
    target_font.underline = source_font.underline
    target_font.size = source_font.size
    target_font.name = source_font.name

    try:
        if source_font.color.rgb:
            target_font.color.rgb = source_font.color.rgb
    except Exception:
        pass


def _copy_paragraph(source_para, target_para):
    for run in list(target_para.runs):
        target_para._p.remove(run._r)
    target_para.alignment = source_para.alignment
    target_para.level = source_para.level
    target_para.space_before = source_para.space_before
    target_para.space_after = source_para.space_after
    target_para.line_spacing = source_para.line_spacing

    if not source_para.runs:
        target_para.text = source_para.text
        return

    for source_run in source_para.runs:
        target_run = target_para.add_run()
        target_run.text = source_run.text
        _copy_font(source_run.font, target_run.font)


def _copy_shape(source_shape, target_slide):
    """Copy a non-placeholder shape to the target slide."""
    st = source_shape.shape_type

    # Picture
    if st == MSO_SHAPE_TYPE.PICTURE:
        try:
            image = source_shape.image
            target_slide.shapes.add_picture(
                BytesIO(image.blob),
                source_shape.left,
                source_shape.top,
                source_shape.width,
                source_shape.height,
            )
            return True
        except Exception as e:
            print(f"  [跳过图片] {e}")
            return False

    # Table
    if st == MSO_SHAPE_TYPE.TABLE:
        try:
            src_tbl = source_shape.table
            rows, cols = len(src_tbl.rows), len(src_tbl.columns)
            tbl = target_slide.shapes.add_table(
                rows, cols,
                source_shape.left, source_shape.top,
                source_shape.width, source_shape.height,
            ).table

            for r in range(rows):
                for c in range(cols):
                    src_cell = src_tbl.cell(r, c)
                    tgt_cell = tbl.cell(r, c)
                    tgt_cell.text = src_cell.text
                    if src_cell.text_frame.paragraphs:
                        src_p = src_cell.text_frame.paragraphs[0]
                        tgt_p = tgt_cell.text_frame.paragraphs[0]
                        tgt_p.alignment = src_p.alignment
                        if src_p.runs and tgt_p.runs:
                            src_run = src_p.runs[0]
                            tgt_run = tgt_p.runs[0]
                            if src_run.font.size:
                                tgt_run.font.size = src_run.font.size
                            if src_run.font.bold is not None:
                                tgt_run.font.bold = src_run.font.bold
                            if src_run.font.name:
                                tgt_run.font.name = src_run.font.name
            return True
        except Exception as e:
            print(f"  [跳过表格] {e}")
            return False

    # Group
    if st == MSO_SHAPE_TYPE.GROUP:
        print(f"  [跳过] 组合形状暂不支持")
        return False

    # Chart
    if st == MSO_SHAPE_TYPE.CHART:
        print(f"  [跳过] 图表暂不支持，请手动复制")
        return False

    # Text box / AutoShape / anything with text frame
    if source_shape.has_text_frame:
        try:
            if st == MSO_SHAPE_TYPE.AUTO_SHAPE:
                new_shape = target_slide.shapes.add_shape(
                    source_shape.auto_shape_type,
                    source_shape.left,
                    source_shape.top,
                    source_shape.width,
                    source_shape.height,
                )
                _copy_shape_style(source_shape, new_shape)
            else:
                new_shape = target_slide.shapes.add_textbox(
                    source_shape.left,
                    source_shape.top,
                    source_shape.width,
                    source_shape.height,
                )
            _fill_placeholder_text(source_shape, new_shape)
            return True
        except Exception as e:
            print(f"  [跳过文本框] {e}")
            return False

    # Fallback: XML deep copy for other shapes
    try:
        el = source_shape.element
        new_el = deepcopy(el)
        target_slide.shapes._spTree.insert_element_before(new_el, "p:extLst")
        return True
    except Exception as e:
        print(f"  [跳过形状] {e}")
        return False


def _copy_shape_style(source_shape, target_shape):
    try:
        if source_shape.fill.type:
            target_shape.fill.background()
            if target_shape._element.spPr.solidFill is not None:
                target_shape._element.spPr.remove(target_shape._element.spPr.solidFill)
            source_fill = source_shape._element.spPr.find(qn("a:solidFill"))
            if source_fill is not None:
                target_shape._element.spPr.append(deepcopy(source_fill))
    except Exception:
        pass

    try:
        if source_shape.line.color.rgb:
            target_shape.line.color.rgb = source_shape.line.color.rgb
        target_shape.line.width = source_shape.line.width
    except Exception:
        pass


def _validate_ppt_path(path, label, must_exist=True):
    if not path:
        raise ValueError(f"{label}不能为空")

    ext = os.path.splitext(path)[1].lower()
    if ext != ".pptx":
        raise ValueError(f"{label}必须是 .pptx 文件: {path}")

    if must_exist and not os.path.exists(path):
        raise FileNotFoundError(f"{label}不存在: {path}")


def migrate_ppt(source_path, template_path, output_path, log_print=print):
    source_path = os.path.abspath(os.path.expanduser(source_path))
    template_path = os.path.abspath(os.path.expanduser(template_path))
    output_path = os.path.abspath(os.path.expanduser(output_path))

    logger.info("开始迁移 PPT: source=%s template=%s output=%s", source_path, template_path, output_path)
    _validate_ppt_path(source_path, "源PPT")
    _validate_ppt_path(template_path, "模板PPT")
    _validate_ppt_path(output_path, "输出路径", must_exist=False)

    if os.path.splitext(output_path)[1].lower() != ".pptx":
        raise ValueError("输出路径必须使用 .pptx 后缀")

    if output_path in {source_path, template_path}:
        raise ValueError("输出路径不能覆盖源PPT或模板PPT")

    log_print(f"[信息] 读取源PPT: {source_path}")
    source_prs = Presentation(source_path)

    log_print(f"[信息] 读取模板PPT: {template_path}")
    template_prs = Presentation(template_path)

    total = len(source_prs.slides)
    log_print(f"[信息] 源PPT共 {total} 页，开始迁移...")

    # Build a new presentation by:
    # 1. Copying the template's slide master/theme
    # 2. Creating slides using matched layouts
    # 3. Filling placeholders and copying shapes

    output_prs = Presentation(template_path)
    _remove_all_slides(output_prs)

    for idx, source_slide in enumerate(source_prs.slides):
        log_print(f"[处理] 第 {idx + 1}/{total} 页 (布局: {source_slide.slide_layout.name})")

        layout = _get_layout_by_name(output_prs, source_slide.slide_layout.name)
        new_slide = output_prs.slides.add_slide(layout)

        # Map target placeholders by idx
        target_ph = {}
        for shape in new_slide.shapes:
            if shape.is_placeholder:
                target_ph[shape.placeholder_format.idx] = shape

        copied = 0
        skipped = 0

        for shape in source_slide.shapes:
            if shape.is_placeholder:
                src_idx = shape.placeholder_format.idx
                if src_idx in target_ph:
                    _fill_placeholder_text(shape, target_ph[src_idx])
                    copied += 1
                else:
                    # Placeholder not matched in target layout — try to copy as regular shape
                    if _copy_shape(shape, new_slide):
                        copied += 1
                    else:
                        skipped += 1
            else:
                if _copy_shape(shape, new_slide):
                    copied += 1
                else:
                    skipped += 1

        if skipped:
            log_print(f"  -> 复制 {copied} 个形状，跳过 {skipped} 个")
        else:
            log_print(f"  -> 复制 {copied} 个形状")

    # Ensure output directory exists
    out_dir = os.path.dirname(os.path.abspath(output_path))
    if out_dir and not os.path.exists(out_dir):
        os.makedirs(out_dir)

    log_print(f"[信息] 保存到: {output_path}")
    output_prs.save(output_path)
    log_print(f"[完成] PPT 迁移完成！")
    logger.info("PPT 迁移完成: output=%s", output_path)


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 4:
        print("用法: python src/migratePPT.py <源PPT路径> <模板PPT路径> <输出路径>")
        sys.exit(1)
    migrate_ppt(sys.argv[1], sys.argv[2], sys.argv[3])
